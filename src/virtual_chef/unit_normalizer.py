"""Canonical unit aliases, exact US/metric conversion factors, and name singularization."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from virtual_chef.spice_density import SPICE_GRAMS_PER_TSP

# Tolerance used when checking promotion thresholds (e.g., 3 * 4.92892 ml = 14.78676 ml vs 14.7868 ml tbsp).
_THRESHOLD_REL_EPS = 1e-4


class UnitDimension(StrEnum):
    """Physical measurement dimension for compatibility checks."""

    VOLUME = "volume"
    WEIGHT = "weight"
    COUNT = "count"


class UnitSystem(StrEnum):
    """Measurement system for display unit selection."""

    US = "us"
    METRIC = "metric"
    COUNT = "count"


# Exact conversion factors from Virtual Chef v1 Spec Section 5.3.
VOLUME_TO_ML: dict[str, float] = {
    "tsp": 4.92892,
    "tbsp": 14.7868,
    "fl_oz": 29.5735,
    "cup": 236.588,
    "ml": 1.0,
    "l": 1000.0,
}

WEIGHT_TO_G: dict[str, float] = {
    "oz": 28.3495,
    "lb": 453.592,
    "g": 1.0,
    "kg": 1000.0,
}

METRIC_UNITS: frozenset[str] = frozenset({"ml", "l", "g", "kg"})
US_UNITS: frozenset[str] = frozenset({"tsp", "tbsp", "fl_oz", "cup", "oz", "lb"})
COUNT_UNITS: frozenset[str] = frozenset({"clove", "piece", "whole", "can", "bunch", "stalk", "sprig", "pinch"})

CASE_SENSITIVE_UNIT_ALIASES: dict[str, str] = {
    "t": "tsp",
    "t.": "tsp",
    "T": "tbsp",
    "T.": "tbsp",
}

UNIT_ALIASES: dict[str, str] = {
    "tsp": "tsp",
    "tsp.": "tsp",
    "tsps": "tsp",
    "teaspoon": "tsp",
    "teaspoons": "tsp",
    "tbsp": "tbsp",
    "tbsp.": "tbsp",
    "tbsps": "tbsp",
    "tbs": "tbsp",
    "tbs.": "tbsp",
    "tablespoon": "tbsp",
    "tablespoons": "tbsp",
    "fl_oz": "fl_oz",
    "fl oz": "fl_oz",
    "fl. oz.": "fl_oz",
    "fl. oz": "fl_oz",
    "fl oz.": "fl_oz",
    "fluid oz": "fl_oz",
    "fluid oz.": "fl_oz",
    "fluid ounce": "fl_oz",
    "fluid ounces": "fl_oz",
    "cup": "cup",
    "cups": "cup",
    "c": "cup",
    "c.": "cup",
    "ml": "ml",
    "ml.": "ml",
    "milliliter": "ml",
    "milliliters": "ml",
    "millilitre": "ml",
    "millilitres": "ml",
    "l": "l",
    "l.": "l",
    "liter": "l",
    "liters": "l",
    "litre": "l",
    "litres": "l",
    "oz": "oz",
    "oz.": "oz",
    "ounce": "oz",
    "ounces": "oz",
    "lb": "lb",
    "lb.": "lb",
    "lbs": "lb",
    "lbs.": "lb",
    "pound": "lb",
    "pounds": "lb",
    "g": "g",
    "g.": "g",
    "gram": "g",
    "grams": "g",
    "kg": "kg",
    "kg.": "kg",
    "kilogram": "kg",
    "kilograms": "kg",
    "clove": "clove",
    "cloves": "clove",
    "piece": "piece",
    "pieces": "piece",
    "whole": "whole",
    "can": "can",
    "cans": "can",
    "bunch": "bunch",
    "bunches": "bunch",
    "stalk": "stalk",
    "stalks": "stalk",
    "sprig": "sprig",
    "sprigs": "sprig",
    "pinch": "pinch",
    "pinches": "pinch",
}

_IRREGULAR_SINGULARS: dict[str, str] = {
    "tomatoes": "tomato",
    "potatoes": "potato",
    "mangoes": "mango",
    "jalapenos": "jalapeno",
    "jalapeños": "jalapeño",
    "leaves": "leaf",
    "halves": "half",
    "loaves": "loaf",
    "calves": "calf",
}

_INVARIANT_S_WORDS: frozenset[str] = frozenset(
    {
        "hummus",
        "couscous",
        "asparagus",
        "citrus",
        "lemongrass",
        "watercress",
        "molasses",
        "swiss",
        "bass",
        "grass",
        "cress",
        "grits",
        "oats",
        "greens",
    }
)

_ES_SUFFIX_RE = re.compile(r"(?:ch|sh|x|z)es$")


@dataclass(frozen=True, slots=True)
class MeasuredQuantity:
    """A single normalized (quantity, canonical_unit) measurement."""

    quantity: float
    unit: str | None


def normalize_unit(unit: str | None) -> str | None:
    """Normalize a raw or aliased unit string to its canonical Section 5.3 token."""
    if unit is None:
        return None
    stripped = re.sub(r"\s+", " ", unit).strip()
    if not stripped:
        return None
    if stripped in CASE_SENSITIVE_UNIT_ALIASES:
        return CASE_SENSITIVE_UNIT_ALIASES[stripped]
    lowered = stripped.lower()
    if lowered in UNIT_ALIASES:
        return UNIT_ALIASES[lowered]
    return lowered


def get_unit_dimension(unit: str | None) -> UnitDimension:
    """Return the measurement dimension (volume, weight, or count) for a canonical unit."""
    canonical = normalize_unit(unit)
    if canonical in VOLUME_TO_ML:
        return UnitDimension.VOLUME
    if canonical in WEIGHT_TO_G:
        return UnitDimension.WEIGHT
    return UnitDimension.COUNT


def get_unit_system(unit: str | None) -> UnitSystem:
    """Return the unit system (us, metric, or count) for a canonical unit."""
    canonical = normalize_unit(unit)
    if canonical in METRIC_UNITS:
        return UnitSystem.METRIC
    if canonical in US_UNITS:
        return UnitSystem.US
    return UnitSystem.COUNT


def units_are_compatible(unit_a: str | None, unit_b: str | None) -> bool:
    """Return True if two units can be losslessly merged without inventing density conversions."""
    canon_a = normalize_unit(unit_a)
    canon_b = normalize_unit(unit_b)
    dim_a = get_unit_dimension(canon_a)
    dim_b = get_unit_dimension(canon_b)
    if dim_a != dim_b:
        return False
    if dim_a == UnitDimension.COUNT:
        return canon_a == canon_b
    return True


def to_base_amount(quantity: float, unit: str | None) -> tuple[float, UnitDimension]:
    """Convert ``quantity`` in ``unit`` to its base unit (ml for volume, g for weight, raw for count)."""
    canonical = normalize_unit(unit)
    if canonical in VOLUME_TO_ML:
        return quantity * VOLUME_TO_ML[canonical], UnitDimension.VOLUME
    if canonical in WEIGHT_TO_G:
        return quantity * WEIGHT_TO_G[canonical], UnitDimension.WEIGHT
    return quantity, UnitDimension.COUNT


def round_display_quantity(quantity: float) -> float:
    """Round a merged display quantity to at most 2 decimal places while staying positive."""
    rounded = round(quantity, 2)
    if rounded > 0:
        return rounded
    finer = round(quantity, 4)
    return finer if finer > 0 else quantity


def format_quantity(quantity: float) -> str:
    """Format a quantity rounded to at most 2 decimals, stripping trailing zeros and ``.0``."""
    rounded = round_display_quantity(quantity)
    if rounded.is_integer():
        return str(int(rounded))
    formatted = f"{rounded:.2f}".rstrip("0").rstrip(".")
    if formatted and formatted != "0":
        return formatted
    finer = f"{rounded:.4f}".rstrip("0").rstrip(".")
    if finer and finer != "0":
        return finer
    return f"{rounded:g}"


def _select_volume_display(total_ml: float, contributing_units: set[str]) -> tuple[float, str]:
    all_metric = bool(contributing_units) and contributing_units.issubset(METRIC_UNITS)
    if all_metric:
        if total_ml >= VOLUME_TO_ML["l"] * (1.0 - _THRESHOLD_REL_EPS) or contributing_units == {"l"}:
            return round_display_quantity(total_ml / VOLUME_TO_ML["l"]), "l"
        return round_display_quantity(total_ml), "ml"

    if total_ml >= VOLUME_TO_ML["cup"] * (1.0 - _THRESHOLD_REL_EPS) or contributing_units == {"cup"}:
        return round_display_quantity(total_ml / VOLUME_TO_ML["cup"]), "cup"
    if contributing_units == {"fl_oz"}:
        return round_display_quantity(total_ml / VOLUME_TO_ML["fl_oz"]), "fl_oz"
    if total_ml >= VOLUME_TO_ML["tbsp"] * (1.0 - _THRESHOLD_REL_EPS):
        return round_display_quantity(total_ml / VOLUME_TO_ML["tbsp"]), "tbsp"
    return round_display_quantity(total_ml / VOLUME_TO_ML["tsp"]), "tsp"


def _select_weight_display(total_g: float, contributing_units: set[str]) -> tuple[float, str]:
    all_metric = bool(contributing_units) and contributing_units.issubset(METRIC_UNITS)
    if all_metric:
        if total_g >= WEIGHT_TO_G["kg"] * (1.0 - _THRESHOLD_REL_EPS) or contributing_units == {"kg"}:
            return round_display_quantity(total_g / WEIGHT_TO_G["kg"]), "kg"
        return round_display_quantity(total_g), "g"

    if total_g >= WEIGHT_TO_G["lb"] * (1.0 - _THRESHOLD_REL_EPS) or contributing_units == {"lb"}:
        return round_display_quantity(total_g / WEIGHT_TO_G["lb"]), "lb"
    return round_display_quantity(total_g / WEIGHT_TO_G["oz"]), "oz"


def from_base_amount(
    base_amount: float,
    dimension: UnitDimension,
    *,
    contributing_units: set[str],
    count_unit: str | None = None,
) -> MeasuredQuantity:
    """Convert a base-unit amount (ml, g, or count) back into a readable display quantity."""
    if dimension == UnitDimension.VOLUME:
        qty, display_unit = _select_volume_display(base_amount, contributing_units)
        return MeasuredQuantity(quantity=qty, unit=display_unit)
    if dimension == UnitDimension.WEIGHT:
        qty, display_unit = _select_weight_display(base_amount, contributing_units)
        return MeasuredQuantity(quantity=qty, unit=display_unit)
    return MeasuredQuantity(quantity=round_display_quantity(base_amount), unit=count_unit)


def merge_compatible_quantities(measurements: list[MeasuredQuantity]) -> MeasuredQuantity:
    """Merge a non-empty list of same-dimension compatible measurements into one display quantity.

    Raises ``ValueError`` if ``measurements`` is empty or contains incompatible units.
    """
    if not measurements:
        msg = "Cannot merge an empty list of measurements"
        raise ValueError(msg)

    first_unit = normalize_unit(measurements[0].unit)
    dimension = get_unit_dimension(first_unit)
    contributing_units: set[str] = set()
    total_base = 0.0

    for item in measurements:
        canon_unit = normalize_unit(item.unit)
        if not units_are_compatible(first_unit, canon_unit):
            msg = f"Incompatible units cannot be merged: {first_unit!r} vs {canon_unit!r}"
            raise ValueError(msg)
        base_amount, _ = to_base_amount(item.quantity, canon_unit)
        total_base += base_amount
        if canon_unit is not None:
            contributing_units.add(canon_unit)

    return from_base_amount(
        total_base,
        dimension,
        contributing_units=contributing_units,
        count_unit=first_unit,
    )


def _singularize_word(word: str) -> str:
    if word in _IRREGULAR_SINGULARS:
        return _IRREGULAR_SINGULARS[word]
    if word in _INVARIANT_S_WORDS or len(word) <= 3:
        return word
    if word.endswith(("ss", "us", "is")):
        return word
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and _ES_SUFFIX_RE.search(word):
        return word[:-2]
    if word.endswith("s"):
        return word[:-1]
    return word


_DENSITY_STRIP_PREFIXES: tuple[str, ...] = (
    "freshly ground",
    "freshly",
    "organic",
    "dried",
    "ground",
    "coarse",
    "kosher",
    "fine",
    "pure",
    "sea",
)


def normalize_ingredient_name(name: str) -> str:
    """Return canonical lowercase, whitespace-normalized, singularized ingredient name."""
    normalized_quotes = name.replace("\u2019", "'").replace("\u2018", "'")
    cleaned = re.sub(r"\s+", " ", normalized_quotes).strip(" ,;-").lower()
    if not cleaned:
        return ""
    words = cleaned.split(" ")
    words[-1] = _singularize_word(words[-1])
    return " ".join(words)


def _fold_ascii(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _lookup_density_exact(normalized: str) -> Decimal | None:
    if normalized in SPICE_GRAMS_PER_TSP:
        return SPICE_GRAMS_PER_TSP[normalized]
    folded = _fold_ascii(normalized)
    return SPICE_GRAMS_PER_TSP.get(folded)


def _lookup_density_with_prefixes(normalized: str) -> Decimal | None:
    candidate = normalized
    while True:
        stripped_any = False
        for prefix in _DENSITY_STRIP_PREFIXES:
            token = f"{prefix} "
            if candidate.startswith(token):
                remainder = candidate[len(token) :].strip()
                if remainder:
                    candidate = remainder
                    stripped_any = True
                    hit = _lookup_density_exact(candidate)
                    if hit is not None:
                        return hit
                    break
        if not stripped_any:
            return None


def lookup_spice_density_g_per_tsp(*names: str) -> Decimal | None:
    """Return curated grams-per-teaspoon density for an explicitly mapped spice/seasoning, else ``None``.

    Checks exact normalized keys across all candidate names (in priority order) before
    falling back to stripping leading culinary modifiers (e.g. ``dried``, ``ground``,
    ``freshly ground``). Never guesses densities for unmapped ingredients.
    """
    normalized_candidates = [norm for raw in names if (norm := normalize_ingredient_name(raw))]
    for candidate in normalized_candidates:
        hit = _lookup_density_exact(candidate)
        if hit is not None:
            return hit
    for candidate in normalized_candidates:
        hit = _lookup_density_with_prefixes(candidate)
        if hit is not None:
            return hit
    return None
