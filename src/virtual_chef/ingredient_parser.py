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
# Order longest/most-specific number forms first (including hyphenated mixed numbers like "1-1/2").
_SINGLE_NUM = (
    rf"(?:\d+\s+\d+/\d+|\d+-\d+/\d+|\d+\s*[{_UNICODE_FRAC_CLASS}]"
    rf"|\d+/\d+|[{_UNICODE_FRAC_CLASS}]|\d+(?:\.\d+)?|\.\d+)"
)
_ATTACHED_UNIT_LOOKAHEAD = r"(?:kg|ml|oz|lb|lbs|tsp|tbsp|cup|cups|g|l)(?:\.|\s|$)"
_HYPHEN_MIXED_RE = re.compile(r"^(\d+)-(\d+/\d+)$")

_RANGE_RE = re.compile(
    rf"^(?P<low>{_SINGLE_NUM})\s*(?P<sep>[-–—]|\bto\b)\s*(?P<high>{_SINGLE_NUM})(?=\s|{_ATTACHED_UNIT_LOOKAHEAD}|$)",
    re.IGNORECASE,
)
_SINGLE_QTY_RE = re.compile(
    rf"^(?P<qty>{_SINGLE_NUM})(?=\s|{_ATTACHED_UNIT_LOOKAHEAD}|$)",
    re.IGNORECASE,
)
_ALTERNATIVE_RE = re.compile(r"\bor\b", re.IGNORECASE)
_TRAILING_QUALIFIER_RE = re.compile(
    r"\s+(to taste|as needed|for serving|for garnish|for topping|optional)$",
    re.IGNORECASE,
)
# Match real HTML tags/comments only so escaped/literal comparisons like "<1/4 inch" are preserved.
_HTML_TAG_RE = re.compile(r"<!--.*?-->|</?[A-Za-z][^>]*>", re.DOTALL)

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

# Following words where leading "whole" is an ingredient modifier, not a count unit
# (e.g. "2 whole wheat tortillas", "2 whole grain buns").
_WHOLE_MODIFIER_NEXT_WORDS: frozenset[str] = frozenset(
    {
        "wheat",
        "grain",
        "grains",
        "milk",
        "oat",
        "oats",
        "kernel",
        "peeled",
        "black",
        "white",
        "allspice",
        "clove",
        "cloves",
        "nutmeg",
        "peppercorn",
        "peppercorns",
        "seed",
        "seeds",
        "almond",
        "almonds",
    }
)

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


def _normalize_mixed_display(token: str) -> str:
    decoded = decode_unicode_fraction(token.strip())
    return _HYPHEN_MIXED_RE.sub(r"\1 \2", decoded)


def _parse_number_token(token: str) -> float:
    """Parse a single numeric token (mixed number, fraction, decimal, or int)."""
    cleaned = _normalize_mixed_display(token)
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

    Returns ``(quantity, remainder, range_note)``. Malformed fractions (such as
    zero denominators) are treated as unquantified rather than raising.
    """
    range_match = _RANGE_RE.match(text)
    if range_match is not None:
        low_raw = range_match.group("low").strip()
        high_raw = range_match.group("high").strip()
        sep = range_match.group("sep").strip().lower()
        try:
            low_val = _parse_number_token(low_raw)
            high_val = _parse_number_token(high_raw)
        except ValueError:
            return None, text, None
        remainder = text[range_match.end() :].lstrip()
        # Handle standalone hyphenated mixed numbers like "1-1/2" when regex backtracks.
        if sep in {"-", "–", "—"} and low_raw.isdigit() and 0 < high_val < 1:
            return low_val + high_val, remainder, None
        upper = max(low_val, high_val)
        if upper <= 0:
            return None, text, None
        low_display = _normalize_mixed_display(low_raw)
        high_display = _normalize_mixed_display(high_raw)
        return upper, remainder, f"range {low_display}-{high_display}"

    single_match = _SINGLE_QTY_RE.match(text)
    if single_match is not None:
        try:
            qty = _parse_number_token(single_match.group("qty"))
        except ValueError:
            return None, text, None
        if qty <= 0:
            return None, text, None
        remainder = text[single_match.end() :].lstrip()
        return qty, remainder, None

    return None, text, None


def _unwrap_outer_parens(text: str) -> str:
    """Strip redundant outer wrapping parentheses while keeping inner balanced groups."""
    cleaned = text.strip()
    while len(cleaned) >= 2 and cleaned[0] == "(" and cleaned[-1] == ")":
        depth = 0
        wraps_whole = True
        for idx, ch in enumerate(cleaned):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and idx < len(cleaned) - 1:
                    wraps_whole = False
                    break
        if not wraps_whole or depth != 0:
            break
        cleaned = cleaned[1:-1].strip()
    return cleaned


def _find_matching_close_paren(text: str, start: int) -> int | None:
    depth = 0
    for idx in range(start, len(text)):
        if text[idx] == "(":
            depth += 1
        elif text[idx] == ")":
            depth -= 1
            if depth == 0:
                return idx
    return None


def _find_matching_open_paren(text: str, end: int) -> int | None:
    depth = 0
    for idx in range(end, -1, -1):
        if text[idx] == ")":
            depth += 1
        elif text[idx] == "(":
            depth -= 1
            if depth == 0:
                return idx
    return None


def _extract_leading_parens(text: str, notes: list[str]) -> str:
    """Pull balanced leading parenthetical chunks (e.g. '(14.5 oz)') into notes."""
    remaining = text
    while remaining.startswith("("):
        close_idx = _find_matching_close_paren(remaining, 0)
        if close_idx is None:
            break
        inner = _unwrap_outer_parens(remaining[1:close_idx])
        if inner:
            notes.append(inner)
        remaining = remaining[close_idx + 1 :].lstrip()
    return remaining


def _extract_trailing_parens(text: str) -> tuple[str, list[str]]:
    """Strip balanced trailing parenthetical chunks, returning ``(remainder, extracted_notes)``."""
    remaining = text.rstrip()
    extracted_reversed: list[str] = []
    while remaining.endswith(")"):
        open_idx = _find_matching_open_paren(remaining, len(remaining) - 1)
        if open_idx is None:
            break
        candidate_rest = remaining[:open_idx].rstrip()
        if not candidate_rest:
            break
        inner = _unwrap_outer_parens(remaining[open_idx + 1 : -1])
        if inner:
            extracted_reversed.append(inner)
        remaining = candidate_rest
    extracted_reversed.reverse()
    return remaining, extracted_reversed


def _split_first_top_level_comma(text: str) -> tuple[str, str | None]:
    """Split ``text`` on the first comma occurring outside any parentheses."""
    depth = 0
    for idx, ch in enumerate(text):
        if ch == "(":
            depth += 1
        elif ch == ")" and depth > 0:
            depth -= 1
        elif ch == "," and depth == 0:
            return text[:idx].strip(), text[idx + 1 :].strip()
    return text.strip(), None


def _strip_leading_of(remainder: str) -> str:
    if remainder.lower().startswith("of "):
        return remainder[3:].lstrip()
    return remainder


def _extract_unit(text: str) -> tuple[str | None, str]:
    """Extract a canonical Section 5.3 unit from the start of ``text``."""
    for pattern, canonical in _MULTIWORD_UNITS:
        match = pattern.match(text)
        if match is not None:
            return canonical, _strip_leading_of(text[match.end() :].lstrip())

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
    if canonical == "whole":
        first_next = remainder.split(None, 1)[0].strip(",;.").lower() if remainder else ""
        if first_next in _WHOLE_MODIFIER_NEXT_WORDS:
            return None, text

    return canonical, _strip_leading_of(remainder)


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
    without_tags = _HTML_TAG_RE.sub(" ", raw)
    cleaned_raw = re.sub(r"\s+", " ", html.unescape(without_tags).replace("\xa0", " ")).strip()
    if not cleaned_raw:
        msg = "Ingredient line cannot be empty"
        raise ValueError(msg)

    working = cleaned_raw
    notes: list[str] = []

    quantity, working, range_note = _extract_quantity(working)
    if range_note is not None:
        notes.append(range_note)

    unit: str | None = None
    if quantity is not None:
        working = _extract_leading_parens(working, notes)
        unit, working = _extract_unit(working)
        working = _extract_leading_parens(working, notes)

    working, line_trailing_notes = _extract_trailing_parens(working)
    head, tail = _split_first_top_level_comma(working)
    head, head_trailing_notes = _extract_trailing_parens(head)
    notes.extend(head_trailing_notes)

    if tail:
        tail_clean = _unwrap_outer_parens(tail)
        if tail_clean:
            notes.append(tail_clean)
    notes.extend(line_trailing_notes)

    qualifier_match = _TRAILING_QUALIFIER_RE.search(head)
    if qualifier_match is not None:
        candidate_name = head[: qualifier_match.start()].strip(" ,-")
        if candidate_name:
            notes.append(qualifier_match.group(1).strip().lower())
            head = candidate_name

    name = re.sub(r"\s+", " ", head).strip(" ,;-").lower()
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
