"""Deterministic parser turning raw recipe ingredient strings into Ingredient models."""

from __future__ import annotations

import html
import re
from fractions import Fraction

from virtual_chef.aisle_classifier import classify_aisle
from virtual_chef.models import Ingredient

UNICODE_FRACTIONS: dict[str, tuple[int, int]] = {
    "¼": (1, 4),
    "½": (1, 2),
    "¾": (3, 4),
    "⅐": (1, 7),
    "⅑": (1, 9),
    "⅒": (1, 10),
    "⅓": (1, 3),
    "⅔": (2, 3),
    "⅕": (1, 5),
    "⅖": (2, 5),
    "⅗": (3, 5),
    "⅘": (4, 5),
    "⅙": (1, 6),
    "⅚": (5, 6),
    "⅛": (1, 8),
    "⅜": (3, 8),
    "⅝": (5, 8),
    "⅞": (7, 8),
}

_UNICODE_FRAC_CLASS = "".join(UNICODE_FRACTIONS.keys())
_SINGLE_NUM = rf"(?:\d+\s+\d+/\d+|\d+\s*[{_UNICODE_FRAC_CLASS}]|\d+/\d+|[{_UNICODE_FRAC_CLASS}]|\d+(?:\.\d+)?|\.\d+)"
_ATTACHED_UNIT_LOOKAHEAD = r"(?:kg|ml|oz|lb|lbs|tsp|tbsp|cup|cups|g|l)(?:\.|\s|$)"

_RANGE_RE = re.compile(
    rf"^(?P<low>{_SINGLE_NUM})\s*(?P<sep>[-–—]|\bto\b)\s*(?P<high>{_SINGLE_NUM})(?=\s|{_ATTACHED_UNIT_LOOKAHEAD}|$)",
    re.IGNORECASE,
)
_SINGLE_QTY_RE = re.compile(
    rf"^(?P<qty>{_SINGLE_NUM})(?=\s|{_ATTACHED_UNIT_LOOKAHEAD}|$)",
    re.IGNORECASE,
)
_LEADING_PAREN_RE = re.compile(r"^\(([^()]+)\)\s*")
_TRAILING_PAREN_RE = re.compile(r"\s*\(([^()]+)\)\s*$")
_ALTERNATIVE_RE = re.compile(r"\bor\b", re.IGNORECASE)
_TRAILING_QUALIFIER_RE = re.compile(
    r"\s+(to taste|as needed|for serving|for garnish|for topping|optional)$",
    re.IGNORECASE,
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")

# Multi-word canonical units checked before single-token units.
_MULTIWORD_UNITS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^(?:fluid\s+ounces?|fluid\s+oz\.?|fl\.?\s*oz\.?|fl_oz)(?=\s|$)", re.IGNORECASE), "fl_oz"),
)

# Case-sensitive unit abbreviations (Section 5.3: t. -> tsp, T. -> tbsp).
_CASE_SENSITIVE_UNITS: dict[str, str] = {
    "t": "tsp",
    "t.": "tsp",
    "T": "tbsp",
    "T.": "tbsp",
}

# Case-insensitive canonical unit lookup matching Section 5.3 tokens.
_UNIT_ALIASES: dict[str, str] = {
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

_SINGLE_TOKEN_RE = re.compile(r"^([A-Za-z_]+\.?)(?=\s|$)")

# Safe unambiguous leading prep adjectives (Section 5.2).
# Ordered longest-first so multi-word phrases match before single words.
_LEADING_PREP_PREFIXES: tuple[str, ...] = (
    "finely chopped",
    "roughly chopped",
    "coarsely chopped",
    "freshly chopped",
    "finely diced",
    "thinly sliced",
    "freshly grated",
    "finely minced",
    "chopped",
    "minced",
    "diced",
    "sliced",
    "grated",
    "peeled",
    "halved",
    "quartered",
    "julienned",
    "cubed",
    "trimmed",
    "seeded",
    "pitted",
)

# Product compounds where a leading participle identifies the grocery item itself.
_PROTECTED_PRODUCT_PHRASES: frozenset[str] = frozenset(
    {
        "diced tomatoes",
        "fire-roasted diced tomatoes",
        "crushed tomatoes",
        "stewed tomatoes",
        "sliced almonds",
        "grated parmesan",
        "grated parmesan cheese",
        "crushed red pepper",
        "crushed red pepper flakes",
        "peeled garlic",
        "pitted olives",
        "pitted kalamata olives",
        "pitted dates",
    }
)


def decode_unicode_fraction(text: str) -> str:
    """Replace Unicode vulgar fractions with ASCII equivalents for display/parsing."""
    result: list[str] = []
    for idx, ch in enumerate(text):
        frac = UNICODE_FRACTIONS.get(ch)
        if frac is None:
            result.append(ch)
            continue
        num, den = frac
        if idx > 0 and text[idx - 1].isdigit():
            result.append(f" {num}/{den}")
        else:
            result.append(f"{num}/{den}")
    return "".join(result)


def _parse_number_token(token: str) -> float:
    """Parse a single numeric token (mixed number, fraction, decimal, or int)."""
    cleaned = decode_unicode_fraction(token.strip())
    parts = cleaned.split()
    total = Fraction(0)
    for part in parts:
        if "/" in part:
            num_str, den_str = part.split("/", 1)
            den = int(den_str)
            if den == 0:
                msg = f"Invalid fraction with zero denominator: {token!r}"
                raise ValueError(msg)
            total += Fraction(int(num_str), den)
        else:
            total += Fraction(part)
    return float(total)


def _extract_quantity(text: str) -> tuple[float | None, str, str | None]:
    """Extract leading quantity (range, mixed number, fraction, decimal, or int).

    Returns ``(quantity, remainder, range_note)``.
    """
    range_match = _RANGE_RE.match(text)
    if range_match is not None:
        low_raw = range_match.group("low").strip()
        high_raw = range_match.group("high").strip()
        sep = range_match.group("sep").strip().lower()
        low_val = _parse_number_token(low_raw)
        high_val = _parse_number_token(high_raw)
        remainder = text[range_match.end() :].lstrip()
        # Handle hyphenated mixed numbers like "1-1/2" (integer followed by proper fraction < 1).
        if sep in {"-", "–", "—"} and low_raw.isdigit() and 0 < high_val < 1:
            return low_val + high_val, remainder, None
        upper = max(low_val, high_val)
        if upper <= 0:
            return None, text, None
        low_display = decode_unicode_fraction(low_raw)
        high_display = decode_unicode_fraction(high_raw)
        return upper, remainder, f"range {low_display}-{high_display}"

    single_match = _SINGLE_QTY_RE.match(text)
    if single_match is not None:
        qty = _parse_number_token(single_match.group("qty"))
        if qty <= 0:
            return None, text, None
        remainder = text[single_match.end() :].lstrip()
        return qty, remainder, None

    return None, text, None


def _extract_leading_parens(text: str, notes: list[str]) -> str:
    """Pull leading parenthetical chunks (e.g. '(14.5 oz)') into notes."""
    remaining = text
    while True:
        match = _LEADING_PAREN_RE.match(remaining)
        if match is None:
            break
        inner = match.group(1).strip()
        if inner:
            notes.append(inner)
        remaining = remaining[match.end() :].lstrip()
    return remaining


def _extract_unit(text: str) -> tuple[str | None, str]:
    """Extract a canonical Section 5.3 unit from the start of ``text``."""
    for pattern, canonical in _MULTIWORD_UNITS:
        match = pattern.match(text)
        if match is not None:
            return canonical, text[match.end() :].lstrip()

    token_match = _SINGLE_TOKEN_RE.match(text)
    if token_match is None:
        return None, text

    token = token_match.group(1)
    canonical = _CASE_SENSITIVE_UNITS.get(token)
    if canonical is None:
        canonical = _UNIT_ALIASES.get(token.lower())
    if canonical is None:
        return None, text

    remainder = text[token_match.end() :].lstrip()
    if remainder.lower().startswith("of "):
        remainder = remainder[3:].lstrip()
    return canonical, remainder


def _strip_leading_prep(name: str, *, unit: str | None, notes: list[str]) -> str:
    """Strip safe, unambiguous leading prep adjectives when not part of a product name."""
    if unit == "can" or name in _PROTECTED_PRODUCT_PHRASES:
        return name
    for prefix in _LEADING_PREP_PREFIXES:
        prefix_with_space = f"{prefix} "
        if name.startswith(prefix_with_space):
            stripped = name[len(prefix_with_space) :].strip()
            if stripped:
                notes.append(prefix)
                return stripped
    return name


def _dedupe_notes(notes: list[str]) -> str | None:
    seen: set[str] = set()
    unique: list[str] = []
    for note in notes:
        cleaned = re.sub(r"\s+", " ", note).strip(" ,;")
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            unique.append(cleaned)
    return ", ".join(unique) if unique else None


def parse_ingredient(raw: str, *, warnings: list[str] | None = None) -> Ingredient:
    """Parse a raw recipe ingredient string into a normalized ``Ingredient``.

    Non-fatal diagnostics (such as alternatives like ``"lime or lemon"``) are
    appended to ``warnings`` when a list is provided.
    """
    cleaned_raw = _HTML_TAG_RE.sub("", html.unescape(raw)).replace("\xa0", " ").strip()
    if not cleaned_raw:
        msg = "Ingredient line cannot be empty"
        raise ValueError(msg)

    working = re.sub(r"\s+", " ", cleaned_raw)
    notes: list[str] = []

    quantity, working, range_note = _extract_quantity(working)
    if range_note is not None:
        notes.append(range_note)

    unit: str | None = None
    if quantity is not None:
        working = _extract_leading_parens(working, notes)
        unit, working = _extract_unit(working)
        working = _extract_leading_parens(working, notes)

    # Extract trailing parenthetical notes before splitting on commas so commas
    # inside parentheses stay intact.
    while True:
        trailing_paren = _TRAILING_PAREN_RE.search(working)
        if trailing_paren is None:
            break
        candidate_rest = working[: trailing_paren.start()].strip()
        if not candidate_rest:
            break
        inner = trailing_paren.group(1).strip()
        if inner:
            notes.append(inner)
        working = candidate_rest

    if "," in working:
        head, tail = working.split(",", 1)
        working = head.strip()
        tail_clean = tail.strip()
        if tail_clean:
            notes.append(tail_clean)

    qualifier_match = _TRAILING_QUALIFIER_RE.search(working)
    if qualifier_match is not None:
        candidate_name = working[: qualifier_match.start()].strip(" ,-")
        if candidate_name:
            notes.append(qualifier_match.group(1).strip().lower())
            working = candidate_name

    name = re.sub(r"\s+", " ", working).strip(" ,;-").lower()
    if not name:
        name = cleaned_raw.lower()

    name = _strip_leading_prep(name, unit=unit, notes=notes)

    if _ALTERNATIVE_RE.search(name) and warnings is not None:
        warnings.append(f"Alternative ingredient preserved as-is: '{name}'")

    return Ingredient(
        raw=cleaned_raw,
        quantity=quantity,
        unit=unit,
        name=name,
        notes=_dedupe_notes(notes),
        aisle=classify_aisle(name),
    )
