# AGENTS.md

Concise developer and agent reference for `virtual-chef`.

## Architecture

- Pure, stateless, credential-free Python 3.12+ core under `src/virtual_chef/` (`src/` layout).
- Zero LLM calls or external scraping frameworks: stdlib `html.parser` + `httpx` + `pydantic>=2`.
- CLI entry point: `virtual-chef` (`virtual_chef.cli:main`).
  - `virtual-chef ingest <url> [--html-file <path>]` — extracts `schema.org/Recipe` JSON-LD and prints canonical `Recipe` JSON to `stdout` (structured `ErrorPayload` JSON to `stderr` with non-zero exit code on failure).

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
uv run virtual-chef ingest https://downshiftology.com/recipes/mediterranean-chicken-bowl/ --html-file tests/fixtures/downshiftology.html
```

## Conventions

- Mirror `TeamMind` (`uv`, `hatchling`, `pytest`) and `Ideator` (`ruff` strict lint/format, `pyright` strict mode).
- Use `from __future__ import annotations` in all modules (enforced by Ruff `FA`).
- Keep functions small and well within complexity limits (`max-complexity = 15`, `max-branches = 15`, `max-statements = 50`).
- Never introduce network calls into `tests/`.
