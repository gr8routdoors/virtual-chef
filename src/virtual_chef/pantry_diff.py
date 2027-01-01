"""Deterministic meal-plan scaling, unit merging, pantry subtraction, and aisle sorting."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass

from virtual_chef.aisle_classifier import classify_aisle
from virtual_chef.models import (
    Aisle,
    ExcludedPantryItem,
    PlanDiffInput,
    PlanDiffOutput,
    PlanSelection,
    ShoppingItem,
)
from virtual_chef.unit_normalizer import (
    MeasuredQuantity,
    UnitDimension,
    format_quantity,
    get_unit_dimension,
    merge_compatible_quantities,
    normalize_ingredient_name,
    normalize_unit,
)

# Exact allowlisted culinary-modifier prefixes from Virtual Chef v1 Spec Section 5.4.
ALLOWED_PANTRY_PREFIXES: frozenset[str] = frozenset(
    {
        "extra virgin",
        "extra-virgin",
        "light",
        "virgin",
        "unrefined",
        "organic",
        "fresh",
        "dried",
        "ground",
        "whole",
        "kosher",
        "sea",
        "fine",
        "coarse",
        "unsalted",
        "low-sodium",
        "low sodium",
    }
)

# Longest-first ordering ensures multi-word prefixes (e.g. "extra virgin") match before shorter ones ("virgin").
_ORDERED_PANTRY_PREFIXES: tuple[str, ...] = tuple(sorted(ALLOWED_PANTRY_PREFIXES, key=len, reverse=True))

# Canonical shopping aisle sort order from Virtual Chef v1 Spec Section 5.6.
AISLE_SORT_ORDER: dict[Aisle, int] = {
    Aisle.PRODUCE: 0,
    Aisle.PROTEIN: 1,
    Aisle.DAIRY_REFRIGERATED: 2,
    Aisle.GRAINS_DRY_GOODS: 3,
    Aisle.CANNED_JARRED: 4,
    Aisle.FROZEN: 5,
    Aisle.SPICES_OILS: 6,
    Aisle.OTHER: 7,
}

_CONTAINER_SIZE_RE = re.compile(
    r"\b(?P<qty>\d+(?:\.\d+)?)\s*-?\s*(?P<unit>fl\.?\s*oz\.?|fluid\s+ounces?|ounces?|oz\.?|pounds?|lbs?\.?|grams?|g\.?|ml\.?|liters?|l\.?)\b",
    re.IGNORECASE,
)

type _BucketKey = tuple[str, str | None, str | None]


@dataclass(frozen=True, slots=True)
class _ScaledIngredient:
    name: str
    raw_name: str
    quantity: float | None
    unit: str | None
    aisle: Aisle
    notes: str | None
    source: str


def _classify_ingredient_aisle(explicit_aisle: Aisle, raw_name: str, canonical_name: str) -> Aisle:
    if explicit_aisle != Aisle.OTHER:
        return explicit_aisle
    by_raw = classify_aisle(raw_name)
    if by_raw != Aisle.OTHER:
        return by_raw
    return classify_aisle(canonical_name)


def _extract_container_size(notes: str | None) -> str | None:
    if not notes:
        return None
    match = _CONTAINER_SIZE_RE.search(notes)
    if match is None:
        return None
    qty = float(match.group("qty"))
    unit = normalize_unit(match.group("unit"))
    if unit is None:
        return None
    return f"{format_quantity(qty)} {unit}"


def format_display(name: str, quantity: float | None, unit: str | None) -> str:
    """Format a ShoppingItem ``display`` string per Virtual Chef v1 Spec Section 5.6."""
    cleaned = name.strip()
    title_name = cleaned[:1].upper() + cleaned[1:] if cleaned else ""
    if quantity is not None and unit is not None:
        return f"{title_name} — {format_quantity(quantity)} {unit}"
    if quantity is not None:
        return f"{title_name} — {format_quantity(quantity)}"
    return title_name


def _build_pantry_lookup(plan_input: PlanDiffInput) -> dict[str, str]:
    lookup: dict[str, str] = {}
    for entry in plan_input.pantry_in_stock:
        exact_label = entry.item.strip()
        normalized = normalize_ingredient_name(exact_label)
        if normalized and normalized not in lookup:
            lookup[normalized] = exact_label
    return lookup


def match_pantry_item(canonical_name: str, pantry_lookup: dict[str, str]) -> str | None:
    """Match a canonical ingredient name against in-stock pantry items (Section 5.4).

    Matches only via exact normalized match OR stripping allowlisted leading
    culinary-modifier prefixes. Never performs unrestricted substring matching.
    """
    normalized = normalize_ingredient_name(canonical_name)
    if not normalized:
        return None
    if normalized in pantry_lookup:
        return pantry_lookup[normalized]

    candidate = normalized
    while True:
        stripped_any = False
        for prefix in _ORDERED_PANTRY_PREFIXES:
            prefix_token = f"{prefix} "
            if candidate.startswith(prefix_token):
                remainder = candidate[len(prefix_token) :].strip()
                if remainder:
                    candidate = remainder
                    stripped_any = True
                    if candidate in pantry_lookup:
                        return pantry_lookup[candidate]
                    break
        if not stripped_any:
            return None


def _scale_selection(selection: PlanSelection, warnings: list[str]) -> list[_ScaledIngredient]:
    recipe = selection.recipe
    factor = 1.0
    if selection.target_servings is not None:
        if recipe.servings is not None and recipe.servings > 0:
            factor = float(selection.target_servings) / float(recipe.servings)
        else:
            warnings.append(
                f"Cannot scale '{recipe.title}' to {format_quantity(float(selection.target_servings))} "
                "servings because recipe.servings is null; using factor 1.0"
            )

    scaled: list[_ScaledIngredient] = []
    for ingredient in recipe.ingredients:
        canonical_name = normalize_ingredient_name(ingredient.name)
        if not canonical_name:
            continue
        canonical_unit = normalize_unit(ingredient.unit)
        scaled_qty = ingredient.quantity * factor if ingredient.quantity is not None else None
        aisle = _classify_ingredient_aisle(ingredient.aisle, ingredient.name, canonical_name)
        scaled.append(
            _ScaledIngredient(
                name=canonical_name,
                raw_name=ingredient.name,
                quantity=scaled_qty,
                unit=canonical_unit if scaled_qty is not None else None,
                aisle=aisle,
                notes=ingredient.notes,
                source=recipe.title,
            )
        )
    return scaled


def _bucket_key_for_entry(entry: _ScaledIngredient) -> _BucketKey:
    if entry.quantity is None:
        return ("unquantified", None, None)
    dimension = get_unit_dimension(entry.unit)
    if dimension == UnitDimension.VOLUME:
        return (UnitDimension.VOLUME.value, None, None)
    if dimension == UnitDimension.WEIGHT:
        return (UnitDimension.WEIGHT.value, None, None)
    size_key = _extract_container_size(entry.notes) if entry.unit == "can" else None
    return (UnitDimension.COUNT.value, entry.unit, size_key)


def _describe_bucket(key: _BucketKey, entries: list[_ScaledIngredient]) -> str:
    kind, unit_key, size_key = key
    if kind == "unquantified":
        return "unquantified"
    if kind == UnitDimension.COUNT.value:
        if size_key is not None and unit_key is not None:
            return f"{size_key} {unit_key}"
        return unit_key if unit_key is not None else "count"
    sample_unit = entries[0].unit
    return sample_unit if sample_unit is not None else kind


def _dedupe_preserve_order(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _resolve_aisle(canonical_name: str, entries: list[_ScaledIngredient]) -> Aisle:
    for entry in entries:
        if entry.aisle != Aisle.OTHER:
            return entry.aisle
    for entry in entries:
        by_raw = classify_aisle(entry.raw_name)
        if by_raw != Aisle.OTHER:
            return by_raw
    return classify_aisle(canonical_name)


def _merge_name_group(
    canonical_name: str,
    entries: list[_ScaledIngredient],
    warnings: list[str],
) -> list[ShoppingItem]:
    buckets: dict[_BucketKey, list[_ScaledIngredient]] = defaultdict(list)
    for entry in entries:
        buckets[_bucket_key_for_entry(entry)].append(entry)

    if len(buckets) > 1:
        labels = [_describe_bucket(key, bucket_entries) for key, bucket_entries in buckets.items()]
        warnings.append(
            f"Cannot merge incompatible units for '{canonical_name}' ({', '.join(labels)}); "
            "keeping separate shopping items"
        )

    items: list[ShoppingItem] = []
    for key, bucket_entries in buckets.items():
        sources = _dedupe_preserve_order([entry.source for entry in bucket_entries])
        aisle = _resolve_aisle(canonical_name, bucket_entries)
        if key[0] == "unquantified":
            quantity: float | None = None
            unit: str | None = None
        else:
            measurements = [
                MeasuredQuantity(quantity=entry.quantity, unit=entry.unit)
                for entry in bucket_entries
                if entry.quantity is not None
            ]
            merged = merge_compatible_quantities(measurements)
            quantity = merged.quantity
            unit = merged.unit

        items.append(
            ShoppingItem(
                name=canonical_name,
                quantity=quantity,
                unit=unit,
                aisle=aisle,
                sources=sources,
                display=format_display(canonical_name, quantity, unit),
            )
        )
    return items


def compute_plan_diff(plan_input: PlanDiffInput) -> PlanDiffOutput:
    """Scale recipe selections, subtract in-stock pantry staples, merge units, and sort by aisle."""
    warnings: list[str] = []
    pantry_lookup = _build_pantry_lookup(plan_input)

    grouped_to_buy: dict[str, list[_ScaledIngredient]] = defaultdict(list)
    excluded_groups: dict[tuple[str, str], list[str]] = defaultdict(list)

    for selection in plan_input.selections:
        for entry in _scale_selection(selection, warnings):
            matched_pantry = match_pantry_item(entry.name, pantry_lookup)
            if matched_pantry is not None:
                excluded_groups[(entry.name, matched_pantry)].append(entry.source)
            else:
                grouped_to_buy[entry.name].append(entry)

    items: list[ShoppingItem] = []
    for canonical_name, entries in grouped_to_buy.items():
        items.extend(_merge_name_group(canonical_name, entries, warnings))

    items.sort(
        key=lambda item: (
            AISLE_SORT_ORDER[item.aisle],
            item.name,
            item.unit or "",
            item.quantity or 0.0,
        )
    )

    excluded_pantry = [
        ExcludedPantryItem(
            name=name,
            matched_pantry_item=matched_item,
            sources=_dedupe_preserve_order(sources),
        )
        for (name, matched_item), sources in sorted(excluded_groups.items())
    ]

    return PlanDiffOutput(
        items=items,
        excluded_pantry=excluded_pantry,
        warnings=warnings,
    )
