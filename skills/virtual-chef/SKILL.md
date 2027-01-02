---
name: virtual-chef
description: Deterministic recipe ingestion, weekly meal-prep grocery planning, and closed-loop pantry restock/consumption using the bundled virtual-chef Python CLI (from gr8routdoors/virtual-chef trunk, PRs #1-#5), Notion Recipes and Pantry databases, and Todoist Supplies. Use whenever the user asks to import or save a recipe URL into Notion, check or update kitchen pantry staples, plan weekly meals, scale servings, merge recipe ingredients, subtract pantry staples (binary or quantity/unit, including gram-tracked spices/seasonings), restock from a receipt/free-text, decrement cooked meals, or push a grocery list to Todoist Supplies.
---
# Virtual Chef

Run the bundled deterministic Python CLI under `scripts/virtual_chef/` to ingest `schema.org/Recipe` JSON-LD recipes into Notion, compute aisle-sorted pantry-subtracted shopping lists for Todoist `Supplies`, and deterministically apply restock/consume ledger updates.

## Data Store Locations (Notion)

- **Virtual Chef Ops Homepage (read first for live state)** (`Health -> Ops`): `https://app.notion.com/p/4493afbf2c4081cda8eec3d5a7314b1e`
- **Recipes DB** (`Health -> Reference -> Recipes`): `https://app.notion.com/p/6f036a4228a44f08afc0327cff89cc4e` (data source `collection://8ab3cb83-8b95-470d-b789-7c4832e0efe2`)
- **Pantry DB** (`Health -> Reference -> Pantry`): `https://app.notion.com/p/4473afbf2c408181a0f3ccdddf0191dc` (data source `collection://4473afbf-2c40-81e9-89eb-000b2544e3cf`) — columns: `Item`, `Aisle`, `In Stock`, `Track Qty`, `Quantity`, `Unit`, `Notes`, `Aliases` (newline-separated). Policy: set `Track Qty = true` for all spices, seasonings, extracts, oils, and bulk dry goods (stored in `g`, `fl oz`, `lb`, etc.); only produce and short-lived perishables remain binary (`Track Qty = false`).
- **Nutrition & Ingredient Map DB** (`Health -> Reference -> Nutrition & Ingredient Map`): `https://app.notion.com/p/4493afbf2c4081c1bc61def59531cd47` (data source `collection://4493afbf-2c40-8117-ab07-000b5ed25f82`)
- **Recipe Sources** (`Health -> Reference -> Recipe Sources`): `https://app.notion.com/p/4473afbf2c4081129881f8a23c3636f8`
- **Milestone Specs (`Health -> Ops`):** v1 (`https://app.notion.com/p/4473afbf2c408148a07eeaa7aeac094b`), v0.2 (`https://app.notion.com/p/4493afbf2c40818eb43dcf8dbb58fbbf`), v0.3 (`https://app.notion.com/p/4493afbf2c40814c9890d39b38ac6270`)
- **Todoist target**: `Supplies` project (one checkable task per net ingredient using the `display` string, grouped or labeled by `aisle`).

## Running the Bundled CLI

Set `PYTHONPATH` to the skill's `scripts/` directory (runs unmodified from upstream `gr8routdoors/virtual-chef` on Python 3.11+ with pre-installed `pydantic` and `httpx`).

```bash
PYTHONPATH=<skill_dir>/scripts python3 -m virtual_chef.cli ingest <url> [--html-file <path>]
PYTHONPATH=<skill_dir>/scripts python3 -m virtual_chef.cli plan-diff [--input <path>]
PYTHONPATH=<skill_dir>/scripts python3 -m virtual_chef.cli pantry-apply [--input <path>]
```

## Workflows

### 1. Import (or Re-Ingest) a Recipe URL into Notion

1. Run `virtual_chef.cli ingest "<url>"` directly (uses `httpx`; do **not** wrap in stdlib `urllib`—see Gotchas). On error, surface exact `error_code` and `message`; never overwrite a working Notion row on a failed re-ingest.
2. Read the JSON `Recipe` output from stdout and derive `Source Domain` from `source_url`.
3. Create or **partially upsert** the Notion `Recipes` row (matching by `Link`):
   - **New row:** set `Name`, `Link`, `Source Domain`, `Servings`, `Prep Time (min)`, `Status` (`"Try Next"` unless specified `"Rotation"`), `Method`, `Tags`.
   - **Re-ingest (existing row):** overwrite only `## Ingredients`, `## Instructions`, and `## Canonical Data` (plus updated `Servings`/`Prep Time`), **preserving** `Status`, user-added `Tags`, and personal `## Notes`.
4. Keep page body sections in order: `## Ingredients`, `## Instructions`, optional `## Notes`, and `## Canonical Data` toggle (chunk fenced JSON across blocks if >2,000 chars).

### 2. Plan Weekly Meals & Push Shopping Delta to Todoist Supplies

1. Fetch selected recipe pages from Notion and extract the JSON inside `## Canonical Data`.
2. Query Notion `Pantry` where `In Stock == true`. Split non-empty `Aliases` on newlines into `aliases: list[str]`. Send `{"item", "aisle", "aliases"}` for binary perishables (`Track Qty == false`); include `"quantity"` and `"unit"` whenever `Track Qty == true` (including all gram-tracked spices/seasonings and `fl oz` extracts).
3. Pipe `PlanDiffInput` JSON into `python3 -m virtual_chef.cli plan-diff`.
4. Surface `warnings` and `excluded_pantry` clearly, and push `items[]` (`item.display`) to Todoist `Supplies` in aisle order.

### 3. Restock / Consume Pantry (`pantry-apply`, PRs #4-#5)

- Pipe `PantryApplyInput` JSON (`mode`: `"restock"` or `"consume"`, `event_key`, `pantry[]` with Notion `id`, `track_qty`, `quantity`, `unit`, `in_stock`, and newline-split `aliases[]`, plus `deltas[]` for restock or `recipe` + positive `servings_cooked` for consume) into `python3 -m virtual_chef.cli pantry-apply`.
- Exit codes: `1` for validation/input errors (including missing/non-positive `servings_cooked` or `recipe.servings` in `consume` mode), `2` for domain errors (e.g., duplicate Pantry row IDs).
- Always confirm receipt parses in a table before writing; keep `Pantry.Aliases` newline-separated (never comma-delimited) and never persist receipt PII.

## Gotchas

- **Always call `virtual_chef.cli ingest <url>` directly (uses `httpx`).** Do **not** pre-fetch recipe pages with Python stdlib `urllib` or add a `curl` wrapper: WordPress/CDN recipe sites serve large pages (600 KB–1 MB) with `Transfer-Encoding: chunked` and Brotli (`br`), causing stdlib `http.client` (`urllib`) to fail with `IncompleteRead`, while `httpx` handles them cleanly.
- Cross-dimension `tsp`/`tbsp` <-> `g` conversions are performed **only** for explicitly mapped spices, seasonings, and teaspoon-measured staples in `spice_density.py` (`SPICE_GRAMS_PER_TSP`); never guess cross-dimension conversions for unmapped items or silently drop items—surface `warnings` verbatim.
- `eatingwell.com` returns HTTP 402 and is excluded from vetted sources.
- Keep `gr8routdoors/virtual-chef` (default branch `trunk`) as the canonical upstream repo; this bundle runs unmodified upstream code on Python 3.11+ with zero local patches.
