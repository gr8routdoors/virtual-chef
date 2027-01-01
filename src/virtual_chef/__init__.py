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

__all__ = [
    "Aisle",
    "ErrorCode",
    "ErrorPayload",
    "ExcludedPantryItem",
    "Ingredient",
    "PantryItem",
    "PlanDiffInput",
    "PlanDiffOutput",
    "PlanSelection",
    "Recipe",
    "ShoppingItem",
    "VirtualChefError",
    "classify_aisle",
    "extract_recipe_from_html",
    "fetch_html",
    "ingest_recipe",
    "parse_ingredient",
]
