"""Canonical Pydantic schemas and typed error payloads for Virtual Chef v1."""

from __future__ import annotations

import math
from enum import StrEnum
from typing import Literal, TypeAlias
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
    DOMAIN_ERROR = "DOMAIN_ERROR"


class ErrorPayload(BaseModel):
    """Structured JSON error written to stderr on non-zero CLI exit."""

    error_code: ErrorCode
    message: str
    url: str | None = None


class VirtualChefError(Exception):
    """Domain error carrying a structured ErrorPayload and CLI exit code."""

    def __init__(
        self,
        error_code: ErrorCode,
        message: str,
        *,
        url: str | None = None,
        exit_code: int = 1,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.url = url
        self.exit_code = exit_code

    def to_payload(self) -> ErrorPayload:
        """Convert this exception into a serializable ErrorPayload."""
        return ErrorPayload(error_code=self.error_code, message=self.message, url=self.url)


def validate_http_url(value: str) -> str:
    """Validate that ``value`` is an HTTP(S) URL with a valid host and optional port."""
    stripped = value.strip()
    parsed = urlparse(stripped)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or not parsed.hostname:
        msg = f"Invalid HTTP(S) URL: {value!r}"
        raise ValueError(msg)
    try:
        _ = parsed.port
    except ValueError as exc:
        msg = f"Invalid URL port in {value!r}: {exc}"
        raise ValueError(msg) from exc
    return stripped


def _reject_bool(value: object) -> object:
    if isinstance(value, bool):
        msg = "Boolean values are not valid numeric quantities"
        raise ValueError(msg)
    return value


def _validate_positive_finite(value: int | float | None, *, field_name: str) -> int | float | None:
    if value is None:
        return None
    if not math.isfinite(value) or value <= 0:
        msg = f"{field_name} must be a finite positive number when provided"
        raise ValueError(msg)
    return value


class Ingredient(BaseModel):
    """Normalized recipe ingredient parsed from a raw ingredient line."""

    raw: str = Field(min_length=1)
    quantity: float | None = None
    unit: str | None = None
    name: str = Field(min_length=1)
    notes: str | None = None
    aisle: Aisle = Aisle.OTHER

    @field_validator("quantity", mode="before")
    @classmethod
    def _reject_bool_quantity(cls, value: object) -> object:
        return _reject_bool(value)

    @field_validator("quantity")
    @classmethod
    def _validate_quantity(cls, value: float | None) -> float | None:
        validated = _validate_positive_finite(value, field_name="Ingredient quantity")
        return float(validated) if validated is not None else None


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
        return validate_http_url(value)

    @field_validator("servings", "prep_time_min", "cook_time_min", "total_time_min", mode="before")
    @classmethod
    def _reject_bool_numerics(cls, value: object) -> object:
        return _reject_bool(value)

    @field_validator("servings")
    @classmethod
    def _validate_servings(cls, value: int | float | None) -> int | float | None:
        return _validate_positive_finite(value, field_name="servings")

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

    @field_validator("target_servings", mode="before")
    @classmethod
    def _reject_bool_target_servings(cls, value: object) -> object:
        return _reject_bool(value)

    @field_validator("target_servings")
    @classmethod
    def _validate_target_servings(cls, value: int | float | None) -> int | float | None:
        return _validate_positive_finite(value, field_name="target_servings")


def _normalize_aliases(values: list[str]) -> list[str]:
    cleaned: list[str] = []
    for raw in values:
        stripped = raw.strip()
        if stripped:
            cleaned.append(stripped)
    return cleaned


class PantryItem(BaseModel):
    """An evergreen pantry staple currently in stock, optionally quantified."""

    item: str = Field(min_length=1)
    aisle: Aisle | None = None
    quantity: float | None = None
    unit: str | None = None
    aliases: list[str] = Field(default_factory=list[str])

    @field_validator("item")
    @classmethod
    def _validate_item(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            msg = "Pantry item cannot be blank"
            raise ValueError(msg)
        return stripped

    @field_validator("quantity", mode="before")
    @classmethod
    def _reject_bool_quantity(cls, value: object) -> object:
        return _reject_bool(value)

    @field_validator("quantity")
    @classmethod
    def _validate_quantity(cls, value: float | None) -> float | None:
        if value is None:
            return None
        if not math.isfinite(value) or value < 0:
            msg = "PantryItem quantity must be a finite non-negative number when provided"
            raise ValueError(msg)
        return float(value)

    @field_validator("unit")
    @classmethod
    def _validate_unit(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @field_validator("aliases")
    @classmethod
    def _validate_aliases(cls, value: list[str]) -> list[str]:
        return _normalize_aliases(value)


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

    @field_validator("quantity", mode="before")
    @classmethod
    def _reject_bool_quantity(cls, value: object) -> object:
        return _reject_bool(value)

    @field_validator("quantity")
    @classmethod
    def _validate_quantity(cls, value: float | None) -> float | None:
        validated = _validate_positive_finite(value, field_name="ShoppingItem quantity")
        return float(validated) if validated is not None else None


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


PantryApplyMode: TypeAlias = Literal["restock", "consume"]


def _validate_non_blank(value: str, *, field_name: str) -> str:
    stripped = value.strip()
    if not stripped:
        msg = f"{field_name} cannot be blank"
        raise ValueError(msg)
    return stripped


class PantryRow(BaseModel):
    """An existing Pantry row passed into ``pantry-apply``."""

    id: str = Field(min_length=1)
    item: str = Field(min_length=1)
    aisle: str = Field(min_length=1)
    track_qty: bool
    quantity: float | None = None
    unit: str | None = None
    in_stock: bool
    aliases: list[str] = Field(default_factory=list[str])

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        return _validate_non_blank(value, field_name="PantryRow id")

    @field_validator("item")
    @classmethod
    def _validate_item(cls, value: str) -> str:
        return _validate_non_blank(value, field_name="PantryRow item")

    @field_validator("aisle")
    @classmethod
    def _validate_aisle(cls, value: str) -> str:
        return _validate_non_blank(value, field_name="PantryRow aisle")

    @field_validator("quantity", mode="before")
    @classmethod
    def _reject_bool_quantity(cls, value: object) -> object:
        return _reject_bool(value)

    @field_validator("quantity")
    @classmethod
    def _validate_quantity(cls, value: float | None) -> float | None:
        if value is None:
            return None
        if not math.isfinite(value) or value < 0:
            msg = "PantryRow quantity must be a finite non-negative number when provided"
            raise ValueError(msg)
        return float(value)

    @field_validator("unit")
    @classmethod
    def _validate_unit(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @field_validator("aliases")
    @classmethod
    def _validate_aliases(cls, value: list[str]) -> list[str]:
        return _normalize_aliases(value)


class PantryDelta(BaseModel):
    """A restock delta line passed into ``pantry-apply`` in ``restock`` mode."""

    item: str = Field(min_length=1)
    quantity: float | None = None
    unit: str | None = None
    aisle: str = Aisle.OTHER.value

    @field_validator("item")
    @classmethod
    def _validate_item(cls, value: str) -> str:
        return _validate_non_blank(value, field_name="PantryDelta item")

    @field_validator("aisle")
    @classmethod
    def _validate_aisle(cls, value: str) -> str:
        stripped = value.strip()
        return stripped or Aisle.OTHER.value

    @field_validator("quantity", mode="before")
    @classmethod
    def _reject_bool_quantity(cls, value: object) -> object:
        return _reject_bool(value)

    @field_validator("quantity")
    @classmethod
    def _validate_quantity(cls, value: float | None) -> float | None:
        if value is None:
            return None
        if not math.isfinite(value):
            msg = "PantryDelta quantity must be a finite number when provided"
            raise ValueError(msg)
        return float(value)

    @field_validator("unit")
    @classmethod
    def _validate_unit(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class PantryApplyInput(BaseModel):
    """Input contract for ``virtual-chef pantry-apply``."""

    mode: PantryApplyMode
    event_key: str = Field(min_length=1)
    pantry: list[PantryRow] = Field(default_factory=list[PantryRow])
    deltas: list[PantryDelta] = Field(default_factory=list[PantryDelta])
    recipe: Recipe | None = None
    servings_cooked: float | None = None

    @field_validator("event_key")
    @classmethod
    def _validate_event_key(cls, value: str) -> str:
        return _validate_non_blank(value, field_name="event_key")

    @field_validator("servings_cooked", mode="before")
    @classmethod
    def _reject_bool_servings_cooked(cls, value: object) -> object:
        return _reject_bool(value)

    @field_validator("servings_cooked")
    @classmethod
    def _validate_servings_cooked(cls, value: float | None) -> float | None:
        if value is None:
            return None
        if not math.isfinite(value):
            msg = "servings_cooked must be a finite number when provided"
            raise ValueError(msg)
        return float(value)


class PantryAppliedItem(BaseModel):
    """A single applied pantry row update returned by ``pantry-apply``."""

    id: str = Field(min_length=1)
    item: str = Field(min_length=1)
    prev_quantity: float | None = None
    new_quantity: float | None = None
    unit: str | None = None
    prev_in_stock: bool
    new_in_stock: bool
    depleted: bool


class PantryNewCandidate(BaseModel):
    """An unmatched restock delta proposed as a new Pantry row."""

    item: str = Field(min_length=1)
    quantity: float | None = None
    unit: str | None = None
    aisle: str = Field(min_length=1)


class PantrySkippedItem(BaseModel):
    """A matched pantry row skipped by ``pantry-apply`` (e.g. binary staple)."""

    id: str | None = None
    item: str = Field(min_length=1)
    reason: str = Field(min_length=1)


class PantryApplyOutput(BaseModel):
    """Output contract for ``virtual-chef pantry-apply``."""

    event_key: str = Field(min_length=1)
    mode: PantryApplyMode
    applied: list[PantryAppliedItem] = Field(default_factory=list[PantryAppliedItem])
    new_candidates: list[PantryNewCandidate] = Field(default_factory=list[PantryNewCandidate])
    skipped: list[PantrySkippedItem] = Field(default_factory=list[PantrySkippedItem])
    warnings: list[str] = Field(default_factory=list[str])
