"""Canonical Pydantic schemas and typed error payloads for Virtual Chef v1."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator


class Aisle(StrEnum):
    """Canonical grocery aisles matching the Notion Pantry/Supplies schema."""

    PRODUCE = "Produce"
    PROTEIN = "Protein"
    DAIRY_REFRIGERATED = "Dairy & Refrigerated"
    GRAINS_DRY_GOODS = "Grains & Dry Goods"
    SPICES_OILS = "Spices & Oils"
    CANNED_JARRED = "Canned & Jarred"
    FROZEN = "Frozen"
    OTHER = "Other"


class ErrorCode(StrEnum):
    """Structured error codes emitted on stderr by the CLI."""

    HTTP_ERROR = "HTTP_ERROR"
    TIMEOUT = "TIMEOUT"
    NOT_HTML = "NOT_HTML"
    RECIPE_NOT_FOUND = "RECIPE_NOT_FOUND"
    INVALID_INPUT = "INVALID_INPUT"
    SCHEMA_ERROR = "SCHEMA_ERROR"


class ErrorPayload(BaseModel):
    """Structured JSON error written to stderr on non-zero CLI exit."""

    error_code: ErrorCode
    message: str
    url: str | None = None


class VirtualChefError(Exception):
    """Domain error carrying a structured ErrorPayload."""

    def __init__(self, error_code: ErrorCode, message: str, *, url: str | None = None) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.url = url

    def to_payload(self) -> ErrorPayload:
        """Convert this exception into a serializable ErrorPayload."""
        return ErrorPayload(error_code=self.error_code, message=self.message, url=self.url)


def _validate_http_url(value: str) -> str:
    stripped = value.strip()
    parsed = urlparse(stripped)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        msg = f"Invalid HTTP(S) URL: {value!r}"
        raise ValueError(msg)
    return stripped


class Ingredient(BaseModel):
    """Normalized recipe ingredient parsed from a raw ingredient line."""

    raw: str = Field(min_length=1)
    quantity: float | None = None
    unit: str | None = None
    name: str = Field(min_length=1)
    notes: str | None = None
    aisle: Aisle = Aisle.OTHER

    @field_validator("quantity")
    @classmethod
    def _validate_quantity(cls, value: float | None) -> float | None:
        if value is not None and value <= 0:
            msg = "Ingredient quantity must be positive when provided"
            raise ValueError(msg)
        return value


class Recipe(BaseModel):
    """Canonical recipe contract (schema_version 1.0)."""

    schema_version: Literal["1.0"] = "1.0"
    title: str = Field(min_length=1)
    source_url: str
    servings: int | float | None = None
    prep_time_min: int | None = None
    cook_time_min: int | None = None
    total_time_min: int | None = None
    ingredients: list[Ingredient] = Field(default_factory=list[Ingredient])
    instructions: list[str] = Field(default_factory=list[str])
    tags: list[str] = Field(default_factory=list[str])
    methods: list[str] = Field(default_factory=list[str])

    @field_validator("source_url")
    @classmethod
    def _validate_source_url(cls, value: str) -> str:
        return _validate_http_url(value)

    @field_validator("servings")
    @classmethod
    def _validate_servings(cls, value: int | float | None) -> int | float | None:
        if value is not None and value <= 0:
            msg = "servings must be positive when provided"
            raise ValueError(msg)
        return value

    @field_validator("prep_time_min", "cook_time_min", "total_time_min")
    @classmethod
    def _validate_non_negative_minutes(cls, value: int | None) -> int | None:
        if value is not None and value < 0:
            msg = "Duration minutes must be non-negative when provided"
            raise ValueError(msg)
        return value


class PlanSelection(BaseModel):
    """A single meal selection for plan-diff input."""

    recipe: Recipe
    target_servings: int | float | None = None

    @field_validator("target_servings")
    @classmethod
    def _validate_target_servings(cls, value: int | float | None) -> int | float | None:
        if value is not None and value <= 0:
            msg = "target_servings must be positive when provided"
            raise ValueError(msg)
        return value


class PantryItem(BaseModel):
    """An evergreen pantry staple currently in stock."""

    item: str = Field(min_length=1)
    aisle: Aisle | None = None


class PlanDiffInput(BaseModel):
    """Input contract for plan-diff."""

    selections: list[PlanSelection]
    pantry_in_stock: list[PantryItem] = Field(default_factory=list[PantryItem])


class ShoppingItem(BaseModel):
    """A single merged shopping list line item."""

    name: str = Field(min_length=1)
    quantity: float | None = None
    unit: str | None = None
    aisle: Aisle
    sources: list[str] = Field(default_factory=list[str])
    display: str = Field(min_length=1)


class ExcludedPantryItem(BaseModel):
    """An ingredient excluded because it matched an in-stock pantry staple."""

    name: str = Field(min_length=1)
    matched_pantry_item: str = Field(min_length=1)
    sources: list[str] = Field(default_factory=list[str])


class PlanDiffOutput(BaseModel):
    """Output contract for plan-diff (schema_version 1.0)."""

    schema_version: Literal["1.0"] = "1.0"
    items: list[ShoppingItem] = Field(default_factory=list[ShoppingItem])
    excluded_pantry: list[ExcludedPantryItem] = Field(default_factory=list[ExcludedPantryItem])
    warnings: list[str] = Field(default_factory=list[str])
