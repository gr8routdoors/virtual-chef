"""Command-line interface for virtual-chef."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import NoReturn

from virtual_chef.jsonld_parser import ingest_recipe
from virtual_chef.models import ErrorCode, ErrorPayload, VirtualChefError, validate_http_url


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


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the ``virtual-chef`` CLI."""
    parser = _build_parser()

    try:
        args = parser.parse_args(argv)
        if args.command == "ingest":
            return _run_ingest(url=args.url, html_file=args.html_file)
        raise VirtualChefError(ErrorCode.INVALID_INPUT, f"Unsupported command: {args.command!r}")
    except VirtualChefError as exc:
        _emit_error(exc.to_payload())
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
