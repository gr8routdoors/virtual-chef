"""Deterministic meal-plan scaling, unit merging, pantry subtraction, and aisle sorting."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TypeAlias, TypeVar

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
    US_UNITS,
    VOLUME_TO_ML,
    WEIGHT_TO_G,
    MeasuredQuantity,
    UnitDimension,
    format_quantity,
    from_base_amount,
    get_unit_dimension,
    lookup_spice_density_g_per_tsp,
    merge_compatible_quantities,
    normalize_ingredient_name,
    normalize_unit,
    to_base_amount,
    units_are_compatible,
)

# Relative tolerance for checking full pantry coverage across rounded US/metric factors
# (e.g., 3 tsp = 14.78676 ml covers 1 tbsp = 14.7868 ml).
_COVERAGE_REL_EPS = 1e-4

# Allowlisted culinary-modifier prefixes (Section 5.4 + common spice/extract phrasing).
ALLOWED_PANTRY_PREFIXES: frozenset[str] = frozenset(
    {
        "extra virgin",
        "extra-virgin",
        "light",
        "virgin",
        "unrefined",
        "organic",
        "fresh",
        "freshly",
        "dried",
        "ground",
        "whole",
        "kosher",
        "sea",
        "fine",
        "coarse",
        "pure",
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

_BucketKey: TypeAlias = tuple[str, str | None, str | None]
_T = TypeVar("_T")


@dataclass(frozen=True, slots=True)
class _ScaledIngredient:
    name: str
    raw_name: str
    quantity: float | None
    unit: str | None
    aisle: Aisle
    notes: str | None
    source: str


@dataclass(slots=True)
class _PantryLot:
    dimension: UnitDimension
    unit: str | None
    remaining_base: float
    original_label: str


@dataclass(slots=True)
class _PantryStock:
    label: str
    is_binary: bool = False
    lots: list[_PantryLot] = field(default_factory=list[_PantryLot])
    aliases: list[str] = field(default_factory=list[str])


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


def find_matching_pantry_key(canonical_name: str, pantry_map: Mapping[str, _T]) -> str | None:
    """Locate a matching normalized key via exact match or allowlisted culinary-modifier prefixes only."""
    normalized = normalize_ingredient_name(canonical_name)
    if not normalized:
        return None
    if normalized in pantry_map:
        return normalized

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
                    if candidate in pantry_map:
                        return candidate
                    break
        if not stripped_any:
            return None


def match_pantry_item(canonical_name: str, pantry_lookup: dict[str, str]) -> str | None:
    """Match a canonical ingredient name against in-stock pantry items (Section 5.4).

    Matches only via exact normalized match OR stripping allowlisted leading
    culinary-modifier prefixes. Never performs unrestricted substring matching.
    """
    matched_key = find_matching_pantry_key(canonical_name, pantry_lookup)
    return pantry_lookup[matched_key] if matched_key is not None else None


def _index_stock_aliases(
    active_stocks: dict[str, _PantryStock],
    warnings: list[str],
) -> dict[str, _PantryStock]:
    indexed: dict[str, _PantryStock] = dict(active_stocks)
    for stock in active_stocks.values():
        for alias in stock.aliases:
            alias_norm = normalize_ingredient_name(alias)
            if not alias_norm:
                continue
            existing = indexed.get(alias_norm)
            if existing is None:
                indexed[alias_norm] = stock
            elif existing is not stock:
                warnings.append(
                    f"Pantry alias {alias!r} on '{stock.label}' collides with '{existing.label}'; "
                    f"keeping '{existing.label}'"
                )
    return indexed


def _build_pantry_stocks(plan_input: PlanDiffInput, warnings: list[str]) -> dict[str, _PantryStock]:
    primary_stocks: dict[str, _PantryStock] = {}
    for entry in plan_input.pantry_in_stock:
        exact_label = entry.item.strip()
        normalized = normalize_ingredient_name(exact_label)
        if not normalized:
            continue
        stock = primary_stocks.get(normalized)
        if stock is None:
            stock = _PantryStock(label=exact_label)
            primary_stocks[normalized] = stock
        for alias in entry.aliases:
            if alias not in stock.aliases:
                stock.aliases.append(alias)

        if entry.quantity is None:
            stock.is_binary = True
            continue
        if entry.quantity <= 0:
            continue

        canon_unit = normalize_unit(entry.unit)
        base_amount, dimension = to_base_amount(entry.quantity, canon_unit)
        lot_label = f"{format_quantity(entry.quantity)} {canon_unit}" if canon_unit else format_quantity(entry.quantity)
        merged_existing = False
        for lot in stock.lots:
            if units_are_compatible(lot.unit, canon_unit):
                lot.remaining_base += base_amount
                lot.original_label = f"{lot.original_label} + {lot_label}"
                merged_existing = True
                break
        if not merged_existing:
            stock.lots.append(
                _PantryLot(
                    dimension=dimension,
                    unit=canon_unit,
                    remaining_base=base_amount,
                    original_label=lot_label,
                )
            )

    active_stocks = {key: stock for key, stock in primary_stocks.items() if stock.is_binary or stock.lots}
    return _index_stock_aliases(active_stocks, warnings)


def _format_pantry_lots(lots: list[_PantryLot]) -> str:
    return ", ".join(lot.original_label for lot in lots)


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


def _shortage_display_units(
    shortage_base: float,
    dimension: UnitDimension,
    contributing_units: set[str],
    pantry_unit: str | None,
) -> set[str]:
    display_units = set(contributing_units)
    if pantry_unit in US_UNITS and contributing_units.issubset(US_UNITS):
        display_units.add(pantry_unit)
    # Step down tiny remainders (< 0.25 cup or < 0.25 lb) so sub-teaspoon/ounce shortages stay readable.
    if (
        dimension == UnitDimension.VOLUME
        and display_units == {"cup"}
        and shortage_base < 0.25 * VOLUME_TO_ML["cup"] * (1.0 - _COVERAGE_REL_EPS)
    ):
        return set()
    if (
        dimension == UnitDimension.WEIGHT
        and display_units == {"lb"}
        and shortage_base < 0.25 * WEIGHT_TO_G["lb"] * (1.0 - _COVERAGE_REL_EPS)
    ):
        return set()
    return display_units


def _find_convertible_lot(
    stock: _PantryStock,
    canonical_name: str,
    first_unit: str | None,
    dimension: UnitDimension,
) -> tuple[_PantryLot, float] | None:
    compatible_lot = next((lot for lot in stock.lots if units_are_compatible(lot.unit, first_unit)), None)
    if compatible_lot is not None:
        return compatible_lot, 1.0

    if dimension not in {UnitDimension.VOLUME, UnitDimension.WEIGHT}:
        return None

    grams_per_tsp = lookup_spice_density_g_per_tsp(stock.label, *stock.aliases, canonical_name)
    if grams_per_tsp is None:
        return None

    target_dimension = UnitDimension.WEIGHT if dimension == UnitDimension.VOLUME else UnitDimension.VOLUME
    cross_lot = next((lot for lot in stock.lots if lot.dimension == target_dimension), None)
    if cross_lot is None:
        return None

    density_g_per_tsp = float(grams_per_tsp)
    if dimension == UnitDimension.VOLUME:
        recipe_base_per_lot_base = VOLUME_TO_ML["tsp"] / density_g_per_tsp
    else:
        recipe_base_per_lot_base = density_g_per_tsp / VOLUME_TO_ML["tsp"]
    return cross_lot, recipe_base_per_lot_base


def _subtract_quantified_pantry_bucket(
    canonical_name: str,
    bucket_key: _BucketKey,
    bucket_entries: list[_ScaledIngredient],
    stock: _PantryStock,
    warnings: list[str],
    excluded_groups: dict[tuple[str, str], list[str]],
) -> ShoppingItem | None:
    sources = _dedupe_preserve_order([entry.source for entry in bucket_entries])
    aisle = _resolve_aisle(canonical_name, bucket_entries)
    has_remaining_stock = any(lot.remaining_base > 0 for lot in stock.lots)

    if bucket_key[0] == "unquantified":
        if has_remaining_stock:
            warnings.append(
                f"Cannot subtract quantified pantry item '{stock.label}' ({_format_pantry_lots(stock.lots)}) "
                f"from unquantified '{canonical_name}'; keeping in shopping list"
            )
        return ShoppingItem(
            name=canonical_name,
            quantity=None,
            unit=None,
            aisle=aisle,
            sources=sources,
            display=format_display(canonical_name, None, None),
        )

    measurements = [
        MeasuredQuantity(quantity=entry.quantity, unit=entry.unit)
        for entry in bucket_entries
        if entry.quantity is not None
    ]
    first_unit = normalize_unit(measurements[0].unit)
    dimension = get_unit_dimension(first_unit)
    contributing_units: set[str] = set()
    needed_base = 0.0
    for item in measurements:
        canon_unit = normalize_unit(item.unit)
        amount, _ = to_base_amount(item.quantity, canon_unit)
        needed_base += amount
        if canon_unit is not None:
            contributing_units.add(canon_unit)

    lot_match = _find_convertible_lot(stock, canonical_name, first_unit, dimension)
    if lot_match is None:
        if has_remaining_stock:
            warnings.append(
                f"Cannot subtract pantry item '{stock.label}' ({_format_pantry_lots(stock.lots)}) from "
                f"'{canonical_name}' ({_describe_bucket(bucket_key, bucket_entries)}): incompatible unit dimensions; "
                "keeping full amount in shopping list"
            )
        merged = from_base_amount(
            needed_base,
            dimension,
            contributing_units=contributing_units,
            count_unit=first_unit,
        )
        return ShoppingItem(
            name=canonical_name,
            quantity=merged.quantity,
            unit=merged.unit,
            aisle=aisle,
            sources=sources,
            display=format_display(canonical_name, merged.quantity, merged.unit),
        )

    compatible_lot, recipe_base_per_lot_base = lot_match
    available_recipe_base = compatible_lot.remaining_base * recipe_base_per_lot_base
    if available_recipe_base > 0 and available_recipe_base >= needed_base * (1.0 - _COVERAGE_REL_EPS):
        consumed_lot_base = needed_base / recipe_base_per_lot_base
        compatible_lot.remaining_base = max(0.0, compatible_lot.remaining_base - consumed_lot_base)
        excluded_groups[(canonical_name, stock.label)].extend(sources)
        return None

    shortage_base = needed_base - available_recipe_base
    compatible_lot.remaining_base = 0.0
    same_dim_pantry_unit = compatible_lot.unit if compatible_lot.dimension == dimension else None
    display_units = (
        _shortage_display_units(shortage_base, dimension, contributing_units, same_dim_pantry_unit)
        if available_recipe_base > 0
        else contributing_units
    )
    net = from_base_amount(
        shortage_base,
        dimension,
        contributing_units=display_units,
        count_unit=first_unit,
    )
    return ShoppingItem(
        name=canonical_name,
        quantity=net.quantity,
        unit=net.unit,
        aisle=aisle,
        sources=sources,
        display=format_display(canonical_name, net.quantity, net.unit),
    )


def _merge_name_group(
    canonical_name: str,
    entries: list[_ScaledIngredient],
    stock: _PantryStock | None,
    warnings: list[str],
    excluded_groups: dict[tuple[str, str], list[str]],
) -> list[ShoppingItem]:
    if stock is not None and stock.is_binary:
        excluded_groups[(canonical_name, stock.label)].extend(entry.source for entry in entries)
        return []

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
        if stock is not None:
            item = _subtract_quantified_pantry_bucket(
                canonical_name,
                key,
                bucket_entries,
                stock,
                warnings,
                excluded_groups,
            )
            if item is not None:
                items.append(item)
            continue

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


def _match_priority(name: str, matched_key: str | None, pantry_stocks: Mapping[str, _PantryStock]) -> int:
    if matched_key is None:
        return 3
    stock = pantry_stocks[matched_key]
    if normalize_ingredient_name(stock.label) == name:
        return 0
    if matched_key == name:
        return 1
    return 2


def compute_plan_diff(plan_input: PlanDiffInput) -> PlanDiffOutput:
    """Scale recipe selections, subtract in-stock pantry staples, merge units, and sort by aisle."""
    warnings: list[str] = []
    pantry_stocks = _build_pantry_stocks(plan_input, warnings)

    grouped_entries: dict[str, list[_ScaledIngredient]] = defaultdict(list)
    for selection in plan_input.selections:
        for entry in _scale_selection(selection, warnings):
            grouped_entries[entry.name].append(entry)

    items: list[ShoppingItem] = []
    excluded_groups: dict[tuple[str, str], list[str]] = defaultdict(list)

    matched_keys = {name: find_matching_pantry_key(name, pantry_stocks) for name in grouped_entries}
    ordered_names = sorted(
        grouped_entries,
        key=lambda name: (_match_priority(name, matched_keys[name], pantry_stocks), name),
    )

    for canonical_name in ordered_names:
        entries = grouped_entries[canonical_name]
        matched_key = matched_keys[canonical_name]
        stock = pantry_stocks[matched_key] if matched_key is not None else None
        items.extend(_merge_name_group(canonical_name, entries, stock, warnings, excluded_groups))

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
