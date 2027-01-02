---
name: virtual-chef
description: Deterministic recipe ingestion and weekly meal-prep grocery planning using the bundled virtual-chef Python CLI (from gr8routdoors/virtual-chef v0.1.0), Notion Recipes and Pantry databases, and Todoist Supplies. Use whenever the user asks to import or save a recipe URL into Notion, check or update kitchen pantry staples, plan weekly meals, scale servings, merge recipe ingredients, subtract pantry staples, or push a grocery list to Todoist Supplies.
---
# Virtual Chef

Run the bundled deterministic Python CLI under `scripts/virtual_chef/` to ingest `schema.org/Recipe` JSON-LD recipes into Notion and compute aisle-sorted, pantry-subtracted shopping lists for Todoist `Supplies`.

## Data Store Locations (Notion)

- **Recipes DB** (`Health -> Reference -> Recipes`): `https://app.notion.com/p/6f036a4228a44f08afc0327cff89cc4e` (data source `collection://8ab3cb83-8b95-470d-b789-7c4832e0efe2`)
- **Pantry DB** (`Health -> Reference -> Pantry`): `https://app.notion.com/p/4473afbf2c408181a0f3ccdddf0191dc` (data source `collection://4473afbf-2c40-81e9-89eb-000b2544e3cf`)
- **Recipe Sources** (`Health -> Reference -> Recipe Sources`): `https://app.notion.com/p/4473afbf2c4081129881f8a23c3636f8`
- **Virtual Chef v1 Spec** (`Health -> Ops -> Virtual Chef v1 Spec`): `https://app.notion.com/p/4473afbf2c408148a07eeaa7aeac094b`
- **Todoist target**: `Supplies` project (one checkable task per net ingredient using the `display` string, grouped or labeled by `aisle`).

## Running the Bundled CLI

Set `PYTHONPATH` to the skill's `scripts/` directory (uses Python 3.11+ with pre-installed `pydantic` and `httpx`).

```bash
PYTHONPATH=<skill_dir>/scripts python3 -m virtual_chef.cli ingest <url> [--html-file <path>]
PYTHONPATH=<skill_dir>/scripts python3 -m virtual_chef.cli plan-diff [--input <path>]
```

## Workflows

### 1. Import a Recipe URL into Notion

1. Run `virtual_chef.cli ingest "<url>"`. If outbound HTTP is blocked or returns an error payload on stderr, surface the exact `error_code` and `message` (do not invent ingredients).
2. Read the JSON `Recipe` output from stdout.
3. Derive `Source Domain` from `source_url` hostname.
4. Create or update a row in the Notion `Recipes` database with:
   - `Name`: `recipe.title`
   - `Link`: `recipe.source_url`
   - `Source Domain`: derived hostname
   - `Servings`: `recipe.servings` (omit if null)
   - `Prep Time (min)`: `recipe.prep_time_min` (fallback to `recipe.total_time_min` if null)
   - `Status`: `"Try Next"` (unless user specifies `"Rotation"`)
   - `Method`: `recipe.methods`
   - `Tags`: `recipe.tags`
5. Populate the Notion page body with three sections in order:
   - `## Ingredients` (human-readable bulleted list using each ingredient's `raw` text)
   - `## Instructions` (numbered list from `recipe.instructions`)
   - `## Canonical Data` toggle containing a single fenced `json` block holding the exact unmodified `Recipe` JSON output.

### 2. Plan Weekly Meals & Push Shopping Delta to Todoist Supplies

1. Fetch the selected recipe pages from Notion and extract the JSON block inside each page's `## Canonical Data` toggle (authoritative source for `plan-diff`).
2. Query the Notion `Pantry` database for all rows where `In Stock` is checked (`true`). Map each row to `{"item": row["Item"], "aisle": row["Aisle"]}`.
3. Build `PlanDiffInput` JSON:

```json
{
  "selections": [
    { "recipe": {}, "target_servings": 6 }
  ],
  "pantry_in_stock": [
    { "item": "olive oil", "aisle": "Spices & Oils" }
  ]
}
```

4. Pipe `PlanDiffInput` into `python3 -m virtual_chef.cli plan-diff` via stdin (or `--input`).
5. Review `warnings` and `excluded_pantry` in the output.
6. Push each entry in `items[]` to Todoist `Supplies` using `item.display` (e.g. `"Fresh parsley - 2 tbsp"`), preserving aisle order. Report the added items, excluded pantry staples, and any warnings clearly to the user.

## Gotchas

- Never guess cross-dimension unit conversions or silently drop items. Surface any `warnings` from `plan-diff` verbatim.
- `Pantry` tracks evergreen staples only (oils, spices, dry goods). Perishables default to "buy" unless the user explicitly says they already have them.
- `eatingwell.com` returns HTTP 402 and is excluded from vetted sources.
- The bundled copy of `jsonld_parser.py` and `pantry_diff.py` converts two Python 3.12 PEP 695 `type X = ...` aliases to standard assignments so the modules run cleanly on Python 3.11 inside the sandbox VM.
- Keep `gr8routdoors/virtual-chef` as the canonical upstream repo; update this skill bundle when a new release changes `src/virtual_chef/`.
