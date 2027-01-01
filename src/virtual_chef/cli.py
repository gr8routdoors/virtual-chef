"""Command-line interface for virtual-chef."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import NoReturn

from pydantic import ValidationError

from virtual_chef.jsonld_parser import ingest_recipe
from virtual_chef.models import ErrorCode, ErrorPayload, PlanDiffInput, VirtualChefError, validate_http_url
from virtual_chef.pantry_diff import compute_plan_diff


class _JsonArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that raises structured VirtualChefError instead of printing plain text."""

    def error(self, message: str) -> NoReturn:
        raise VirtualChefError(ErrorCode.INVALID_INPUT, message)


def _build_parser() -> _JsonArgumentParser:
    parser = _JsonArgumentParser(
        prog="virtual-chef",
        description="Deterministic recipe ingestion and meal-prep shopping diff CLI.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    ingest_parser = subparsers.add_parser(
        "ingest",
        help="Extract a canonical Recipe JSON payload from a recipe URL or local HTML file.",
    )
    ingest_parser.add_argument(
        "url",
        help="Source recipe URL (always required and recorded as source_url).",
    )
    ingest_parser.add_argument(
        "--html-file",
        type=Path,
        default=None,
        help="Optional local HTML file to parse offline instead of fetching the URL.",
    )

    plan_diff_parser = subparsers.add_parser(
        "plan-diff",
        help="Scale selections, merge compatible units, subtract pantry staples, and output shopping items.",
    )
    plan_diff_parser.add_argument(
        "--input",
        dest="input_file",
        type=Path,
        default=None,
        help="Optional path to PlanDiffInput JSON file (reads from stdin when omitted).",
    )
    return parser


def _emit_error(payload: ErrorPayload) -> None:
    sys.stderr.write(payload.model_dump_json() + "\n")


def _validate_url(url: str) -> str:
    try:
        return validate_http_url(url)
    except ValueError as exc:
        raise VirtualChefError(ErrorCode.INVALID_INPUT, str(exc), url=url) from exc


def _run_ingest(url: str, html_file: Path | None) -> int:
    validated_url = _validate_url(url)
    html_text: str | None = None
    if html_file is not None:
        try:
            html_text = html_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise VirtualChefError(
                ErrorCode.INVALID_INPUT,
                f"Failed to read HTML file {str(html_file)!r}: {exc}",
                url=validated_url,
            ) from exc

    recipe = ingest_recipe(validated_url, html_text=html_text)
    sys.stdout.write(recipe.model_dump_json(indent=2) + "\n")
    return 0


def _read_plan_diff_text(input_file: Path | None) -> str:
    if input_file is not None:
        try:
            return input_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise VirtualChefError(
                ErrorCode.INVALID_INPUT,
                f"Failed to read input file {str(input_file)!r}: {exc}",
            ) from exc
    try:
        return sys.stdin.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise VirtualChefError(ErrorCode.INVALID_INPUT, f"Failed to read stdin: {exc}") from exc


def _run_plan_diff(input_file: Path | None) -> int:
    raw_text = _read_plan_diff_text(input_file)
    if not raw_text.strip():
        raise VirtualChefError(ErrorCode.INVALID_INPUT, "Empty JSON input for plan-diff")

    try:
        payload: object = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise VirtualChefError(ErrorCode.INVALID_INPUT, f"Invalid JSON input: {exc}") from exc

    try:
        plan_input = PlanDiffInput.model_validate(payload)
    except ValidationError as exc:
        raise VirtualChefError(ErrorCode.SCHEMA_ERROR, f"Invalid PlanDiffInput payload: {exc}") from exc

    output = compute_plan_diff(plan_input)
    sys.stdout.write(output.model_dump_json(indent=2) + "\n")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the ``virtual-chef`` CLI."""
    parser = _build_parser()

    try:
        args = parser.parse_args(argv)
        if args.command == "ingest":
            return _run_ingest(url=args.url, html_file=args.html_file)
        if args.command == "plan-diff":
            return _run_plan_diff(input_file=args.input_file)
        raise VirtualChefError(ErrorCode.INVALID_INPUT, f"Unsupported command: {args.command!r}")
    except VirtualChefError as exc:
        _emit_error(exc.to_payload())
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
