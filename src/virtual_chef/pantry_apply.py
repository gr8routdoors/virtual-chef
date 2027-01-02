"""Deterministic pantry restocking and consumption ledger (``pantry-apply``)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from virtual_chef.models import (
    ErrorCode,
    Ingredient,
    PantryAppliedItem,
    PantryApplyInput,
    PantryApplyOutput,
    PantryDelta,
    PantryNewCandidate,
    PantryRow,
    PantrySkippedItem,
    VirtualChefError,
)
from virtual_chef.pantry_diff import find_matching_pantry_key
from virtual_chef.unit_normalizer import (
    CASE_SENSITIVE_UNIT_ALIASES,
    UNIT_ALIASES,
    lookup_spice_density_g_per_tsp,
    normalize_ingredient_name,
)

# Subtraction remainder at or below 1e-3 clamps cleanly to 0.0 and marks depleted=True.
DEPLETION_EPSILON = Decimal("0.001")
_OUTPUT_QUANT = Decimal("0.0001")

# Exact NIST US-customary and metric conversion factors in Decimal:
# 1 tbsp = 3 tsp, 1 fl oz = 2 tbsp = 6 tsp, 1 cup = 8 fl oz = 16 tbsp = 48 tsp (all exact).
_VOLUME_TO_ML_DEC: dict[str, Decimal] = {
    "tsp": Decimal("4.92892159375"),
    "tbsp": Decimal("14.78676478125"),
    "fl oz": Decimal("29.5735295625"),
    "cup": Decimal("236.5882365"),
    "ml": Decimal(1),
    "l": Decimal(1000),
}

# Exact NIST avoirdupois and metric conversion factors in Decimal:
# 1 lb = 16 oz (exact), 1 kg = 1000 g (exact).
_WEIGHT_TO_G_DEC: dict[str, Decimal] = {
    "g": Decimal(1),
    "kg": Decimal(1000),
    "oz": Decimal("28.349523125"),
    "lb": Decimal("453.59237"),
}

_DISCRETE_UNITS: frozenset[str] = frozenset({"count", "can"})

_DISCRETE_ALIASES: dict[str, str] = {
    "count": "count",
    "counts": "count",
    "can": "can",
    "cans": "can",
}


@dataclass(slots=True)
class _RowState:
    row: PantryRow
    quantity: Decimal | None
    unit: str | None
    in_stock: bool
    touched: bool = False


def normalize_pantry_apply_unit(unit: str | None) -> str | None:
    """Normalize a unit alias to a supported ``pantry-apply`` canonical unit token.

    Returns ``None`` if ``unit`` is missing, blank, or unsupported/invalid.
    """
    if unit is None:
        return None
    stripped = re.sub(r"\s+", " ", unit).strip()
    if not stripped:
        return None

    if stripped in CASE_SENSITIVE_UNIT_ALIASES:
        token = CASE_SENSITIVE_UNIT_ALIASES[stripped]
    else:
        lowered = stripped.lower()
        if lowered in _DISCRETE_ALIASES:
            return _DISCRETE_ALIASES[lowered]
        token = UNIT_ALIASES.get(lowered)
        if token is None:
            return None

    if token == "fl_oz":
        return "fl oz"
    if token in _VOLUME_TO_ML_DEC or token in _WEIGHT_TO_G_DEC or token in _DISCRETE_UNITS:
        return token
    return None


def convert_decimal_unit(
    amount: Decimal,
    from_unit: str,
    to_unit: str,
    *,
    grams_per_tsp: Decimal | None = None,
) -> Decimal | None:
    """Convert ``amount`` between compatible canonical units using ``Decimal``.

    Performs exact same-dimension conversions (volume<->volume, weight<->weight, or exact
    discrete match). Cross-dimension volume<->weight conversion is allowed **only** when
    an explicit curated ``grams_per_tsp`` spice density is provided; otherwise returns
    ``None`` without guessing.
    """
    if from_unit == to_unit:
        return amount
    if from_unit in _VOLUME_TO_ML_DEC and to_unit in _VOLUME_TO_ML_DEC:
        return (amount * _VOLUME_TO_ML_DEC[from_unit]) / _VOLUME_TO_ML_DEC[to_unit]
    if from_unit in _WEIGHT_TO_G_DEC and to_unit in _WEIGHT_TO_G_DEC:
        return (amount * _WEIGHT_TO_G_DEC[from_unit]) / _WEIGHT_TO_G_DEC[to_unit]
    if grams_per_tsp is not None and grams_per_tsp > 0:
        if from_unit in _VOLUME_TO_ML_DEC and to_unit in _WEIGHT_TO_G_DEC:
            tsp_amount = (amount * _VOLUME_TO_ML_DEC[from_unit]) / _VOLUME_TO_ML_DEC["tsp"]
            return (tsp_amount * grams_per_tsp) / _WEIGHT_TO_G_DEC[to_unit]
        if from_unit in _WEIGHT_TO_G_DEC and to_unit in _VOLUME_TO_ML_DEC:
            grams = amount * _WEIGHT_TO_G_DEC[from_unit]
            tsp_amount = grams / grams_per_tsp
            return (tsp_amount * _VOLUME_TO_ML_DEC["tsp"]) / _VOLUME_TO_ML_DEC[to_unit]
    return None


def _to_clean_float(value: Decimal) -> float:
    quantized = value.quantize(_OUTPUT_QUANT, rounding=ROUND_HALF_UP)
    result = float(quantized)
    return 0.0 if result == 0.0 else result


def _index_pantry_rows(
    rows: list[PantryRow],
    warnings: list[str],
) -> tuple[list[_RowState], dict[str, _RowState]]:
    states: list[_RowState] = []
    by_norm: dict[str, _RowState] = {}
    seen_ids: set[str] = set()

    for row in rows:
        if row.id in seen_ids:
            raise VirtualChefError(
                ErrorCode.DOMAIN_ERROR,
                f"Duplicate pantry row id: {row.id!r}",
                exit_code=2,
            )
        seen_ids.add(row.id)
        qty_dec = Decimal(str(row.quantity)) if row.quantity is not None else None
        state = _RowState(row=row, quantity=qty_dec, unit=row.unit, in_stock=row.in_stock)
        states.append(state)
        norm = normalize_ingredient_name(row.item)
        if not norm:
            continue
        if norm in by_norm:
            warnings.append(
                f"Duplicate normalized pantry item '{row.item}' "
                f"(id={row.id!r} collides with id={by_norm[norm].row.id!r}); keeping first row"
            )
        else:
            by_norm[norm] = state

    # Pass 2: index aliases so primary item names always take precedence over aliases.
    for state in states:
        for alias in state.row.aliases:
            alias_norm = normalize_ingredient_name(alias)
            if not alias_norm:
                continue
            existing = by_norm.get(alias_norm)
            if existing is None:
                by_norm[alias_norm] = state
            elif existing is not state:
                warnings.append(
                    f"Pantry alias {alias!r} on '{state.row.item}' (id={state.row.id!r}) "
                    f"collides with '{existing.row.item}' (id={existing.row.id!r}); keeping first row"
                )

    return states, by_norm


def _apply_restock_delta(
    delta: PantryDelta,
    state: _RowState,
    warnings: list[str],
    skipped_ids: set[str],
    skipped: list[PantrySkippedItem],
) -> None:
    row = state.row
    if not row.track_qty:
        state.in_stock = True
        state.touched = True
        if row.id not in skipped_ids:
            skipped_ids.add(row.id)
            skipped.append(PantrySkippedItem(id=row.id, item=row.item, reason="binary_staple"))
        return

    if delta.quantity is None or delta.quantity <= 0 or delta.unit is None:
        warnings.append(
            f"Restock delta for '{row.item}' is missing a positive quantity or unit "
            f"(quantity={delta.quantity!r}, unit={delta.unit!r}); marking in_stock=true without quantity change"
        )
        state.in_stock = True
        state.touched = True
        return

    delta_unit = normalize_pantry_apply_unit(delta.unit)
    if delta_unit is None:
        warnings.append(
            f"Unsupported or invalid unit {delta.unit!r} on restock delta for '{row.item}'; leaving quantity unchanged"
        )
        return

    delta_qty = Decimal(str(delta.quantity))
    if state.quantity is None and state.unit is None:
        state.quantity = delta_qty
        state.unit = delta_unit
        state.in_stock = True
        state.touched = True
        return

    row_unit = normalize_pantry_apply_unit(state.unit)
    if row_unit is None:
        warnings.append(
            f"Unsupported or missing unit {state.unit!r} on tracked pantry row '{row.item}'; leaving quantity unchanged"
        )
        return

    grams_per_tsp = lookup_spice_density_g_per_tsp(row.item, *row.aliases, delta.item)
    converted = convert_decimal_unit(delta_qty, delta_unit, row_unit, grams_per_tsp=grams_per_tsp)
    if converted is None:
        warnings.append(
            f"Cannot restock '{row.item}' ({delta.unit}) into pantry unit '{state.unit}': "
            "incompatible unit dimensions; leaving quantity unchanged"
        )
        return

    state.quantity = (state.quantity or Decimal(0)) + converted
    state.in_stock = True
    state.touched = True


def _run_restock(apply_input: PantryApplyInput) -> PantryApplyOutput:
    warnings: list[str] = []
    states, by_norm = _index_pantry_rows(apply_input.pantry, warnings)
    skipped: list[PantrySkippedItem] = []
    skipped_ids: set[str] = set()
    new_candidates: list[PantryNewCandidate] = []

    for delta in apply_input.deltas:
        matched_key = find_matching_pantry_key(delta.item, by_norm)
        if matched_key is None:
            normalized_unit = normalize_pantry_apply_unit(delta.unit) if delta.unit is not None else None
            if delta.unit is not None and normalized_unit is None:
                warnings.append(f"Unsupported or invalid unit {delta.unit!r} on unmatched restock item '{delta.item}'")
            candidate_qty = delta.quantity
            if candidate_qty is not None and candidate_qty <= 0:
                warnings.append(
                    f"Non-positive quantity ({candidate_qty!r}) on unmatched restock item '{delta.item}'; "
                    "omitting quantity on new candidate"
                )
                candidate_qty = None
            new_candidates.append(
                PantryNewCandidate(
                    item=delta.item,
                    quantity=candidate_qty,
                    unit=normalized_unit if normalized_unit is not None else delta.unit,
                    aisle=delta.aisle,
                )
            )
            continue

        _apply_restock_delta(delta, by_norm[matched_key], warnings, skipped_ids, skipped)

    applied = [
        PantryAppliedItem(
            id=state.row.id,
            item=state.row.item,
            prev_quantity=state.row.quantity,
            new_quantity=_to_clean_float(state.quantity) if state.quantity is not None else None,
            unit=state.unit,
            prev_in_stock=state.row.in_stock,
            new_in_stock=state.in_stock,
            depleted=False,
        )
        for state in states
        if state.touched
    ]

    return PantryApplyOutput(
        event_key=apply_input.event_key,
        mode=apply_input.mode,
        applied=applied,
        new_candidates=new_candidates,
        skipped=skipped,
        warnings=warnings,
    )


def _apply_consume_ingredient(
    ingredient: Ingredient,
    state: _RowState,
    scale_factor: Decimal,
    warnings: list[str],
    skipped_ids: set[str],
    skipped: list[PantrySkippedItem],
) -> None:
    row = state.row
    if not row.track_qty or state.quantity is None:
        if row.id not in skipped_ids:
            skipped_ids.add(row.id)
            skipped.append(PantrySkippedItem(id=row.id, item=row.item, reason="binary_staple"))
        return

    if ingredient.quantity is None:
        warnings.append(
            f"Cannot consume unquantified ingredient '{ingredient.name}' from tracked pantry item '{row.item}'; "
            "leaving quantity unchanged"
        )
        return

    row_unit = normalize_pantry_apply_unit(state.unit)
    if row_unit is None:
        warnings.append(
            f"Unsupported or missing unit {state.unit!r} on tracked pantry row '{row.item}'; leaving quantity unchanged"
        )
        return

    raw_ing_unit = ingredient.unit
    ing_unit = "count" if raw_ing_unit is None else normalize_pantry_apply_unit(raw_ing_unit)
    if ing_unit is None:
        warnings.append(
            f"Unsupported or invalid unit {raw_ing_unit!r} for ingredient '{ingredient.name}'; "
            f"leaving pantry row '{row.item}' unchanged"
        )
        return

    scaled_qty = Decimal(str(ingredient.quantity)) * scale_factor
    grams_per_tsp = lookup_spice_density_g_per_tsp(row.item, *row.aliases, ingredient.name)
    converted = convert_decimal_unit(scaled_qty, ing_unit, row_unit, grams_per_tsp=grams_per_tsp)
    if converted is None:
        warnings.append(
            f"Cannot consume '{ingredient.name}' ({raw_ing_unit or 'count'}) from pantry item '{row.item}' "
            f"({state.unit}): incompatible unit dimensions; leaving quantity unchanged"
        )
        return

    state.quantity -= converted
    state.touched = True


def _run_consume(apply_input: PantryApplyInput) -> PantryApplyOutput:
    recipe = apply_input.recipe
    if recipe is None:
        raise VirtualChefError(
            ErrorCode.INVALID_INPUT,
            "consume mode requires a recipe payload",
            exit_code=1,
        )
    if apply_input.servings_cooked is None or apply_input.servings_cooked <= 0:
        raise VirtualChefError(
            ErrorCode.INVALID_INPUT,
            "servings_cooked must be a positive number in consume mode",
            exit_code=1,
        )
    if recipe.servings is None or recipe.servings <= 0:
        raise VirtualChefError(
            ErrorCode.INVALID_INPUT,
            "recipe.servings must be a positive number in consume mode",
            exit_code=1,
        )

    warnings: list[str] = []
    states, by_norm = _index_pantry_rows(apply_input.pantry, warnings)
    scale_factor = Decimal(str(apply_input.servings_cooked)) / Decimal(str(recipe.servings))
    skipped: list[PantrySkippedItem] = []
    skipped_ids: set[str] = set()

    for ingredient in recipe.ingredients:
        matched_key = find_matching_pantry_key(ingredient.name, by_norm)
        if matched_key is None:
            continue
        _apply_consume_ingredient(ingredient, by_norm[matched_key], scale_factor, warnings, skipped_ids, skipped)

    applied: list[PantryAppliedItem] = []
    for state in states:
        if not state.touched or state.quantity is None:
            continue
        if state.quantity <= DEPLETION_EPSILON:
            new_quantity = 0.0
            new_in_stock = False
            depleted = True
        else:
            new_quantity = _to_clean_float(state.quantity)
            new_in_stock = True
            depleted = False
        applied.append(
            PantryAppliedItem(
                id=state.row.id,
                item=state.row.item,
                prev_quantity=state.row.quantity,
                new_quantity=new_quantity,
                unit=state.unit,
                prev_in_stock=state.row.in_stock,
                new_in_stock=new_in_stock,
                depleted=depleted,
            )
        )

    return PantryApplyOutput(
        event_key=apply_input.event_key,
        mode=apply_input.mode,
        applied=applied,
        new_candidates=[],
        skipped=skipped,
        warnings=warnings,
    )


def apply_pantry_update(apply_input: PantryApplyInput) -> PantryApplyOutput:
    """Deterministically apply a restock or consume event against Pantry rows."""
    if apply_input.mode == "restock":
        return _run_restock(apply_input)
    return _run_consume(apply_input)
