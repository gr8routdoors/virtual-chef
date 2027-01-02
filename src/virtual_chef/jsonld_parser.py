"""Extract canonical Recipe models from HTML pages containing schema.org/Recipe JSON-LD."""

from __future__ import annotations

import html
import json
import re
from html.parser import HTMLParser
from typing import TypeAlias, cast

import httpx
from pydantic import ValidationError

from virtual_chef.ingredient_parser import UNICODE_FRACTIONS, decode_unicode_fraction, parse_ingredient
from virtual_chef.models import ErrorCode, Ingredient, Recipe, VirtualChefError, validate_http_url

DEFAULT_USER_AGENT = "virtual-chef/0.1 (+https://github.com/gr8routdoors/virtual-chef)"
DEFAULT_TIMEOUT_SECONDS = 15.0

# Reject bare trailing 'T' (e.g. "P0DT") via (?=\d) and accept zero-padded durations (e.g. "P0Y0M0DT30M").
_ISO_DURATION_RE = re.compile(
    r"^P"
    r"(?:(?P<years>\d+)Y)?"
    r"(?:(?P<months>\d+)M)?"
    r"(?:(?P<weeks>\d+(?:\.\d+)?)W)?"
    r"(?:(?P<days>\d+(?:\.\d+)?)D)?"
    r"(?:T(?=\d)(?:(?P<hours>\d+(?:\.\d+)?)H)?(?:(?P<minutes>\d+(?:\.\d+)?)M)?(?:(?P<seconds>\d+(?:\.\d+)?)S)?)?$",
    re.IGNORECASE,
)
# Match real HTML tags/comments only so escaped comparisons like "&lt;1/4 inch ... &gt;165" are preserved.
_HTML_TAG_RE = re.compile(r"<!--.*?-->|</?[A-Za-z][^>]*>", re.DOTALL)
_HTML_COMMENT_WRAPPER_RE = re.compile(r"^\s*(?:<!--|/\*<!\[CDATA\[\*/)\s*|\s*(?:-->|/\*\]\]>\*/)\s*$")
_UNICODE_FRAC_CHARS = "".join(UNICODE_FRACTIONS.keys())
_YIELD_NUM_RE = re.compile(
    rf"(?P<num>\d+\s*[{_UNICODE_FRAC_CHARS}]|\d+\s+\d+/\d+|\d+/\d+|[{_UNICODE_FRAC_CHARS}]|\d+(?:\.\d+)?)"
)

# Deterministic Notion multi-select mappings from Virtual Chef v1 Spec Section 2.
_TAG_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Dessert", ("dessert", "desserts")),
    ("Dinner", ("dinner", "main course", "main dish", "entree", "entrée")),
    ("Easy", ("easy", "quick", "simple")),
    ("Meal Prep", ("meal prep", "meal-prep", "make ahead", "make-ahead")),
    ("Freezer", ("freezer", "freezer-friendly", "freezer friendly")),
    ("Low Sodium", ("low sodium", "low-sodium")),
    ("High Fiber", ("high fiber", "high-fiber")),
)

_METHOD_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Air Fryer", ("air fryer", "air-fryer", "air fried", "air-fried")),
    ("Instant Pot", ("instant pot", "pressure cooker")),
    ("Broiled", ("broil", "broiled", "broiler")),
    ("Stovetop", ("stovetop", "skillet", "saute", "sauté", "stew", "simmer")),
    ("Sheet Pan", ("sheet pan", "sheet-pan", "sheetpan")),
    ("No-Cook", ("no-cook", "no cook")),
)

JsonObject: TypeAlias = dict[str, object]


class _JsonLdScriptExtractor(HTMLParser):
    """Lightweight stdlib HTMLParser that collects <script type="application/ld+json"> bodies."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self._in_jsonld = False
        self._chunks: list[str] = []
        self.blocks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "script":
            return
        for attr_name, attr_value in attrs:
            if attr_name.lower() == "type" and attr_value is not None:
                media_type = attr_value.split(";", 1)[0].strip().lower()
                if media_type == "application/ld+json":
                    self._in_jsonld = True
                    self._chunks = []
                    return

    def handle_data(self, data: str) -> None:
        if self._in_jsonld:
            self._chunks.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script" and self._in_jsonld:
            body = "".join(self._chunks).strip()
            if body:
                self.blocks.append(body)
            self._in_jsonld = False
            self._chunks = []


def _sanitize_text(value: str) -> str:
    """Strip HTML tags, then decode HTML entities and normalize whitespace."""
    without_tags = _HTML_TAG_RE.sub(" ", value)
    unescaped = html.unescape(without_tags).replace("\xa0", " ")
    return re.sub(r"\s+", " ", unescaped).strip()


def _matches_schema_type(node: JsonObject, target: str) -> bool:
    raw_type = node.get("@type")
    target_lower = target.lower()
    if isinstance(raw_type, str):
        return _normalize_type_token(raw_type) == target_lower
    if isinstance(raw_type, list):
        items = cast(list[object], raw_type)
        return any(isinstance(item, str) and _normalize_type_token(item) == target_lower for item in items)
    return False


def _normalize_type_token(raw_type: str) -> str:
    cleaned = raw_type.strip().lower()
    if "/" in cleaned:
        cleaned = cleaned.rsplit("/", 1)[-1]
    if ":" in cleaned:
        cleaned = cleaned.rsplit(":", 1)[-1]
    return cleaned


def _find_recipe_node(payload: object) -> JsonObject | None:
    """Locate the first schema.org Recipe node across top-level dicts, lists, and @graph arrays."""
    if isinstance(payload, list):
        items = cast(list[object], payload)
        for item in items:
            found = _find_recipe_node(item)
            if found is not None:
                return found
        return None

    if not isinstance(payload, dict):
        return None

    node = cast(JsonObject, payload)
    if _matches_schema_type(node, "Recipe"):
        return node

    graph = node.get("@graph")
    if graph is not None:
        found = _find_recipe_node(graph)
        if found is not None:
            return found

    return None


def parse_iso_duration_minutes(value: object) -> int | None:
    """Parse an ISO-8601 duration (e.g. ``PT15M``, ``PT1H30M``, ``P0DT45M``, ``P0Y0M0DT30M``) to minutes."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    match = _ISO_DURATION_RE.match(cleaned)
    if match is None:
        return None

    years = match.group("years")
    months = match.group("months")
    weeks = match.group("weeks")
    days = match.group("days")
    hours = match.group("hours")
    minutes = match.group("minutes")
    seconds = match.group("seconds")
    if all(part is None for part in (years, months, weeks, days, hours, minutes, seconds)):
        return None
    if (years is not None and int(years) != 0) or (months is not None and int(months) != 0):
        return None

    total_minutes = 0.0
    if weeks is not None:
        total_minutes += float(weeks) * 7.0 * 24.0 * 60.0
    if days is not None:
        total_minutes += float(days) * 24.0 * 60.0
    if hours is not None:
        total_minutes += float(hours) * 60.0
    if minutes is not None:
        total_minutes += float(minutes)
    if seconds is not None:
        total_minutes += float(seconds) / 60.0
    return round(total_minutes)


def _parse_numeric_yield_str(text: str) -> int | float | None:
    cleaned = _sanitize_text(text)
    if not cleaned:
        return None
    match = _YIELD_NUM_RE.search(cleaned)
    if match is None:
        return None

    decoded = decode_unicode_fraction(match.group("num").strip())
    parts = decoded.split()
    total = 0.0
    for part in parts:
        if "/" in part:
            num_str, den_str = part.split("/", 1)
            den = int(den_str)
            if den == 0:
                return None
            total += int(num_str) / den
        else:
            total += float(part)

    if total <= 0:
        return None
    if total.is_integer():
        return int(total)
    return round(total, 2)


def parse_recipe_yield(value: object, *, warnings: list[str] | None = None) -> int | float | None:
    """Parse ``recipeYield`` (int, float, str, or list) into a positive serving count."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float):
        if value <= 0:
            return None
        return int(value) if value.is_integer() else round(value, 2)
    if isinstance(value, str):
        parsed = _parse_numeric_yield_str(value)
        if parsed is None and value.strip() and warnings is not None:
            warnings.append(f"Unparseable recipeYield value: {value!r}")
        return parsed
    if isinstance(value, list):
        items = cast(list[object], value)
        for item in items:
            parsed = parse_recipe_yield(item)
            if parsed is not None:
                return parsed
        if items and warnings is not None:
            warnings.append(f"Unparseable recipeYield list: {items!r}")
        return None
    if warnings is not None:
        warnings.append(f"Unsupported recipeYield type: {type(value).__name__}")
    return None


def _flatten_instruction_node(node: object, *, section_prefix: str | None = None) -> list[str]:
    if isinstance(node, str):
        cleaned = _sanitize_text(node)
        if not cleaned:
            return []
        if section_prefix:
            return [f"[{section_prefix}] {cleaned}"]
        return [cleaned]

    if isinstance(node, list):
        items = cast(list[object], node)
        steps: list[str] = []
        for item in items:
            steps.extend(_flatten_instruction_node(item, section_prefix=section_prefix))
        return steps

    if not isinstance(node, dict):
        return []

    obj = cast(JsonObject, node)
    is_section = _matches_schema_type(obj, "HowToSection")
    if is_section or "itemListElement" in obj:
        raw_name = obj.get("name")
        section_name = _sanitize_text(raw_name) if isinstance(raw_name, str) else ""
        effective_prefix = section_name or section_prefix if is_section else section_prefix
        nested_steps = _flatten_instruction_node(obj.get("itemListElement"), section_prefix=effective_prefix)
        if nested_steps or is_section:
            return nested_steps

    text_val = obj.get("text")
    name_val = obj.get("name")
    step_raw = text_val if isinstance(text_val, str) and text_val.strip() else name_val
    if isinstance(step_raw, str):
        return _flatten_instruction_node(step_raw, section_prefix=section_prefix)

    return []


def parse_instructions(raw_instructions: object) -> list[str]:
    """Flatten schema.org ``recipeInstructions`` (strings, HowToStep, HowToSection) in order."""
    if raw_instructions is None:
        return []
    if isinstance(raw_instructions, str):
        lines = [_sanitize_text(line) for line in raw_instructions.splitlines()]
        return [line for line in lines if line]
    return _flatten_instruction_node(raw_instructions)


def _extract_raw_ingredients(raw_ingredients: object) -> list[str]:
    if isinstance(raw_ingredients, str):
        return [line.strip() for line in raw_ingredients.splitlines() if line.strip()]
    if isinstance(raw_ingredients, list):
        items = cast(list[object], raw_ingredients)
        return [item.strip() for item in items if isinstance(item, str) and item.strip()]
    return []


def _collect_metadata_text(node: JsonObject) -> str:
    fragments: list[str] = []
    for key in ("name", "description", "keywords", "recipeCategory", "cookingMethod"):
        val = node.get(key)
        if isinstance(val, str):
            fragments.append(_sanitize_text(val))
        elif isinstance(val, list):
            items = cast(list[object], val)
            fragments.extend(_sanitize_text(item) for item in items if isinstance(item, str))
    return " ".join(fragments).lower()


def _match_controlled_vocab(haystack: str, table: tuple[tuple[str, tuple[str, ...]], ...]) -> list[str]:
    matched: list[str] = []
    for label, keywords in table:
        pattern = r"\b(?:" + "|".join(re.escape(keyword) for keyword in keywords) + r")\b"
        if re.search(pattern, haystack):
            matched.append(label)
    return matched


def _extract_jsonld_blocks(html_text: str) -> list[str]:
    parser = _JsonLdScriptExtractor()
    parser.feed(html_text)
    parser.close()
    return parser.blocks


def extract_recipe_from_html(
    html_text: str,
    *,
    source_url: str,
    warnings: list[str] | None = None,
) -> Recipe:
    """Parse an HTML document containing ``schema.org/Recipe`` JSON-LD into a ``Recipe``."""
    blocks = _extract_jsonld_blocks(html_text)
    recipe_node: JsonObject | None = None
    for block in blocks:
        cleaned_block = _HTML_COMMENT_WRAPPER_RE.sub("", block).strip()
        if not cleaned_block:
            continue
        try:
            payload: object = json.loads(cleaned_block, strict=False)
        except json.JSONDecodeError:
            continue
        recipe_node = _find_recipe_node(payload)
        if recipe_node is not None:
            break

    if recipe_node is None:
        raise VirtualChefError(
            ErrorCode.RECIPE_NOT_FOUND,
            "No schema.org/Recipe JSON-LD block found in HTML document",
            url=source_url,
        )

    raw_title = recipe_node.get("name")
    title = _sanitize_text(raw_title) if isinstance(raw_title, str) else ""
    if not title:
        raise VirtualChefError(
            ErrorCode.SCHEMA_ERROR,
            "Recipe JSON-LD is missing a non-empty 'name' field",
            url=source_url,
        )

    ingredients: list[Ingredient] = []
    for raw_line in _extract_raw_ingredients(recipe_node.get("recipeIngredient")):
        sanitized_line = _sanitize_text(raw_line)
        if not sanitized_line:
            continue
        try:
            ingredients.append(parse_ingredient(sanitized_line, warnings=warnings))
        except ValueError as exc:
            raise VirtualChefError(
                ErrorCode.SCHEMA_ERROR,
                f"Failed to parse recipe ingredient {sanitized_line!r}: {exc}",
                url=source_url,
            ) from exc

    instructions = parse_instructions(recipe_node.get("recipeInstructions"))
    metadata_text = _collect_metadata_text(recipe_node)

    try:
        return Recipe(
            title=title,
            source_url=source_url,
            servings=parse_recipe_yield(recipe_node.get("recipeYield"), warnings=warnings),
            prep_time_min=parse_iso_duration_minutes(recipe_node.get("prepTime")),
            cook_time_min=parse_iso_duration_minutes(recipe_node.get("cookTime")),
            total_time_min=parse_iso_duration_minutes(recipe_node.get("totalTime")),
            ingredients=ingredients,
            instructions=instructions,
            tags=_match_controlled_vocab(metadata_text, _TAG_KEYWORDS),
            methods=_match_controlled_vocab(metadata_text, _METHOD_KEYWORDS),
        )
    except ValidationError as exc:
        raise VirtualChefError(
            ErrorCode.SCHEMA_ERROR,
            f"Extracted recipe failed schema validation: {exc}",
            url=source_url,
        ) from exc


def fetch_html(
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    client: httpx.Client | None = None,
) -> str:
    """Fetch HTML from ``url`` with descriptive User-Agent, redirects, and content-type check."""
    try:
        validated_url = validate_http_url(url)
    except ValueError as exc:
        raise VirtualChefError(ErrorCode.INVALID_INPUT, str(exc), url=url) from exc

    headers = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
    }
    try:
        if client is not None:
            response = client.get(validated_url, headers=headers, timeout=timeout, follow_redirects=True)
        else:
            with httpx.Client(headers=headers, timeout=timeout, follow_redirects=True) as managed_client:
                response = managed_client.get(validated_url)
        response.raise_for_status()
    except httpx.InvalidURL as exc:
        raise VirtualChefError(
            ErrorCode.INVALID_INPUT,
            f"Invalid URL: {exc}",
            url=url,
        ) from exc
    except httpx.TimeoutException as exc:
        raise VirtualChefError(
            ErrorCode.TIMEOUT,
            f"Timed out fetching recipe URL after {timeout:.0f}s: {exc}",
            url=url,
        ) from exc
    except httpx.HTTPStatusError as exc:
        raise VirtualChefError(
            ErrorCode.HTTP_ERROR,
            f"HTTP {exc.response.status_code} fetching recipe URL",
            url=url,
        ) from exc
    except httpx.HTTPError as exc:
        raise VirtualChefError(
            ErrorCode.HTTP_ERROR,
            f"HTTP request failed: {exc}",
            url=url,
        ) from exc

    content_type = response.headers.get("content-type", "")
    media_type = content_type.split(";", 1)[0].strip().lower()
    if media_type not in {"text/html", "application/xhtml+xml"}:
        raise VirtualChefError(
            ErrorCode.NOT_HTML,
            f"Expected HTML content-type, got {content_type!r}",
            url=url,
        )

    return response.text


def ingest_recipe(
    url: str,
    *,
    html_text: str | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    client: httpx.Client | None = None,
    warnings: list[str] | None = None,
) -> Recipe:
    """Ingest a recipe from pre-loaded HTML or by fetching ``url``."""
    document = html_text if html_text is not None else fetch_html(url, timeout=timeout, client=client)
    return extract_recipe_from_html(document, source_url=url, warnings=warnings)
