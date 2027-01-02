"""Virtual Chef deterministic recipe ingestion and shopping diff core."""

from __future__ import annotations

from virtual_chef.aisle_classifier import classify_aisle
from virtual_chef.ingredient_parser import parse_ingredient
from virtual_chef.jsonld_parser import extract_recipe_from_html, fetch_html, ingest_recipe
from virtual_chef.models import (
    Aisle,
    ErrorCode,
    ErrorPayload,
    ExcludedPantryItem,
    Ingredient,
    PantryItem,
    PlanDiffInput,
    PlanDiffOutput,
    PlanSelection,
    Recipe,
    ShoppingItem,
    VirtualChefError,
)
from virtual_chef.pantry_diff import (
    AISLE_SORT_ORDER,
    ALLOWED_PANTRY_PREFIXES,
    compute_plan_diff,
    format_display,
    match_pantry_item,
)
from virtual_chef.unit_normalizer import (
    MeasuredQuantity,
    UnitDimension,
    UnitSystem,
    format_quantity,
    from_base_amount,
    get_unit_dimension,
    get_unit_system,
    merge_compatible_quantities,
    normalize_ingredient_name,
    normalize_unit,
    units_are_compatible,
)

__all__ = [
    "AISLE_SORT_ORDER",
    "ALLOWED_PANTRY_PREFIXES",
    "Aisle",
    "ErrorCode",
    "ErrorPayload",
    "ExcludedPantryItem",
    "Ingredient",
    "MeasuredQuantity",
    "PantryItem",
    "PlanDiffInput",
    "PlanDiffOutput",
    "PlanSelection",
    "Recipe",
    "ShoppingItem",
    "UnitDimension",
    "UnitSystem",
    "VirtualChefError",
    "classify_aisle",
    "compute_plan_diff",
    "extract_recipe_from_html",
    "fetch_html",
    "format_display",
    "format_quantity",
    "from_base_amount",
    "get_unit_dimension",
    "get_unit_system",
    "ingest_recipe",
    "match_pantry_item",
    "merge_compatible_quantities",
    "normalize_ingredient_name",
    "normalize_unit",
    "parse_ingredient",
    "units_are_compatible",
]
