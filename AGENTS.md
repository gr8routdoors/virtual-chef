# AGENTS.md

Concise developer and agent reference for `virtual-chef`.

## Architecture

- Pure, stateless, credential-free Python 3.11+ core under `src/virtual_chef/` (`src/` layout).
- Zero LLM calls or external scraping frameworks: stdlib `html.parser` + `httpx` + `pydantic>=2`.
- CLI entry point: `virtual-chef` (`virtual_chef.cli:main`).
  - `virtual-chef ingest <url> [--html-file <path>]` — extracts `schema.org/Recipe` JSON-LD and prints canonical `Recipe` JSON to `stdout` (structured `ErrorPayload` JSON to `stderr` with non-zero exit code on failure).
  - `virtual-chef plan-diff [--input <path>]` — reads `PlanDiffInput` JSON from `--input` or `stdin`, scales servings, merges compatible units, subtracts in-stock pantry staples, and prints aisle-sorted `PlanDiffOutput` JSON to `stdout`.
  - `virtual-chef pantry-apply [--input <path>]` — reads `PantryApplyInput` JSON (`mode`: `"restock"` or `"consume"`) from `--input` or `stdin` and prints deterministic `PantryApplyOutput` JSON to `stdout` (exit 1 on validation/input errors, exit 2 on domain errors).

## Commands

### Install & Sync

```bash
uv sync
```

### Lint & Format

```bash
uv run ruff check
uv run ruff format --check
```

To auto-format:

```bash
uv run ruff format
```

### Type Check

```bash
uv run pyright
```

### Test

All tests run 100% offline against saved HTML fixtures in `tests/fixtures/`:

```bash
uv run pytest
```

### Run CLI Locally

```bash
uv run virtual-chef ingest https://downshiftology.com/recipes/greek-sheet-pan-chicken/ --html-file tests/fixtures/downshiftology.html
uv run virtual-chef plan-diff --input plan.json
uv run virtual-chef pantry-apply --input pantry_apply.json
```

## Conventions

- Mirror `TeamMind` (`uv`, `hatchling`, `pytest`) and `Ideator` (`ruff` strict lint/format, `pyright` strict mode).
- Use `from __future__ import annotations` in all modules (enforced by Ruff `FA`).
- Keep functions small and well within complexity limits (`max-complexity = 15`, `max-branches = 15`, `max-statements = 50`).
- Never introduce network calls into `tests/`.
