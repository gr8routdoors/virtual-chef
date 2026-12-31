"""Tests for ingredient_parser and aisle_classifier."""

from __future__ import annotations

import pytest

from virtual_chef.aisle_classifier import classify_aisle
from virtual_chef.ingredient_parser import parse_ingredient
from virtual_chef.models import Aisle


class TestQuantityParsing:
    """Verify Section 5.2 quantity parsing order and edge cases."""

    @pytest.mark.parametrize(
        ("raw", "expected_qty", "expected_unit", "expected_name", "expected_notes"),
        [
            ("1 1/2 cups quinoa", 1.5, "cup", "quinoa", None),
            ("1½ tsp ground cumin", 1.5, "tsp", "ground cumin", None),
            ("1-1/2 pounds ground turkey", 1.5, "lb", "ground turkey", None),
            ("2-3 cloves garlic, minced", 3.0, "clove", "garlic", "range 2-3, minced"),
            ("2–3 tablespoons olive oil", 3.0, "tbsp", "olive oil", "range 2-3"),
            ("2 to 3 tbsp olive oil", 3.0, "tbsp", "olive oil", "range 2-3"),
            ("1/2 to 1 tsp red pepper flakes", 1.0, "tsp", "red pepper flakes", "range 1/2-1"),
            ("1/2 cup fresh cilantro, finely chopped", 0.5, "cup", "fresh cilantro", "finely chopped"),
            ("½ cup olive oil", 0.5, "cup", "olive oil", None),
            ("¼ cup lemon juice", 0.25, "cup", "lemon juice", None),
            ("¾ cup brown rice", 0.75, "cup", "brown rice", None),
            ("⅓ cup plain Greek yogurt", 1 / 3, "cup", "plain greek yogurt", None),
            ("⅔ cup cooked farro", 2 / 3, "cup", "cooked farro", None),
            ("⅛ teaspoon cayenne pepper", 0.125, "tsp", "cayenne pepper", None),
            ("2.5 lb salmon fillets", 2.5, "lb", "salmon fillets", None),
            ("240g baby spinach", 240.0, "g", "baby spinach", None),
            ("500ml vegetable broth", 500.0, "ml", "vegetable broth", None),
            ("salt to taste", None, None, "salt", "to taste"),
            ("black pepper", None, None, "black pepper", None),
        ],
    )
    def test_quantities_and_units(
        self,
        raw: str,
        expected_qty: float | None,
        expected_unit: str | None,
        expected_name: str,
        expected_notes: str | None,
    ) -> None:
        ingredient = parse_ingredient(raw)
        assert ingredient.raw == raw
        if expected_qty is None:
            assert ingredient.quantity is None
        else:
            assert ingredient.quantity == pytest.approx(expected_qty)
        assert ingredient.unit == expected_unit
        assert ingredient.name == expected_name
        assert ingredient.notes == expected_notes

    def test_case_sensitive_teaspoon_and_tablespoon(self) -> None:
        tsp_ing = parse_ingredient("1 t. kosher salt")
        tbsp_ing = parse_ingredient("2 T. extra virgin olive oil")
        assert tsp_ing.unit == "tsp"
        assert tsp_ing.name == "kosher salt"
        assert tbsp_ing.unit == "tbsp"
        assert tbsp_ing.name == "extra virgin olive oil"

    def test_multiword_fluid_ounce_aliases(self) -> None:
        for line in (
            "4 fl oz chicken broth",
            "4 fluid ounces chicken broth",
            "4 fl. oz. chicken broth",
        ):
            parsed = parse_ingredient(line)
            assert parsed.quantity == pytest.approx(4.0)
            assert parsed.unit == "fl_oz"
            assert parsed.name == "chicken broth"

    def test_strips_of_after_unit(self) -> None:
        parsed = parse_ingredient("2 cups of baby spinach")
        assert parsed.quantity == pytest.approx(2.0)
        assert parsed.unit == "cup"
        assert parsed.name == "baby spinach"


class TestNotesAndEdgeCases:
    """Verify parenthetical container sizes, prep stripping, HTML entities, and alternatives."""

    def test_parenthetical_container_size_canned_tomatoes(self) -> None:
        parsed = parse_ingredient("1 (14.5 oz) can diced tomatoes")
        assert parsed.raw == "1 (14.5 oz) can diced tomatoes"
        assert parsed.quantity == pytest.approx(1.0)
        assert parsed.unit == "can"
        assert parsed.name == "diced tomatoes"
        assert parsed.notes == "14.5 oz"
        assert parsed.aisle == Aisle.CANNED_JARRED

    def test_parenthetical_container_size_with_comma_prep(self) -> None:
        parsed = parse_ingredient("1 (15 oz) can chickpeas, drained and rinsed")
        assert parsed.quantity == pytest.approx(1.0)
        assert parsed.unit == "can"
        assert parsed.name == "chickpeas"
        assert parsed.notes == "15 oz, drained and rinsed"
        assert parsed.aisle == Aisle.CANNED_JARRED

    def test_parenthetical_after_unit_and_trailing_parenthetical(self) -> None:
        metric_equiv = parse_ingredient("1 pound (450g) boneless skinless chicken breasts")
        assert metric_equiv.quantity == pytest.approx(1.0)
        assert metric_equiv.unit == "lb"
        assert metric_equiv.name == "boneless skinless chicken breasts"
        assert metric_equiv.notes == "450g"

        trailing = parse_ingredient("2 tbsp olive oil (divided)")
        assert trailing.quantity == pytest.approx(2.0)
        assert trailing.unit == "tbsp"
        assert trailing.name == "olive oil"
        assert trailing.notes == "divided"

    def test_safe_leading_prep_stripping(self) -> None:
        garlic = parse_ingredient("2 cloves minced garlic")
        assert garlic.quantity == pytest.approx(2.0)
        assert garlic.unit == "clove"
        assert garlic.name == "garlic"
        assert garlic.notes == "minced"

        cucumber = parse_ingredient("1 cup diced cucumber")
        assert cucumber.name == "cucumber"
        assert cucumber.notes == "diced"

        parsley = parse_ingredient("2 tbsp finely chopped fresh parsley")
        assert parsley.name == "fresh parsley"
        assert parsley.notes == "finely chopped"

    def test_alternative_preserved_with_warning(self) -> None:
        warnings: list[str] = []
        parsed = parse_ingredient("1 lime or lemon, juiced", warnings=warnings)
        assert parsed.quantity == pytest.approx(1.0)
        assert parsed.unit is None
        assert parsed.name == "lime or lemon"
        assert parsed.notes == "juiced"
        assert len(warnings) == 1
        assert "lime or lemon" in warnings[0]

    def test_html_entities_decoded(self) -> None:
        parsed = parse_ingredient("1 &frac12; cups Frank&#x27;s hot sauce &amp; butter")
        assert parsed.raw == "1 ½ cups Frank's hot sauce & butter"
        assert parsed.quantity == pytest.approx(1.5)
        assert parsed.unit == "cup"
        assert parsed.name == "frank's hot sauce & butter"

    def test_empty_ingredient_raises(self) -> None:
        with pytest.raises(ValueError, match="empty"):
            parse_ingredient("   ")


class TestAisleClassifier:
    """Verify deterministic keyword classification across all 8 Notion aisles."""

    @pytest.mark.parametrize(
        ("name", "expected_aisle"),
        [
            ("frozen broccoli florets", Aisle.FROZEN),
            ("frozen peas", Aisle.FROZEN),
            ("diced tomatoes", Aisle.CANNED_JARRED),
            ("low-sodium chicken broth", Aisle.CANNED_JARRED),
            ("coconut milk", Aisle.CANNED_JARRED),
            ("chickpeas", Aisle.CANNED_JARRED),
            ("garlic powder", Aisle.SPICES_OILS),
            ("extra virgin olive oil", Aisle.SPICES_OILS),
            ("dried oregano", Aisle.SPICES_OILS),
            ("fresh oregano", Aisle.PRODUCE),
            ("cauliflower rice", Aisle.PRODUCE),
            ("english cucumber", Aisle.PRODUCE),
            ("plain greek yogurt", Aisle.DAIRY_REFRIGERATED),
            ("egg", Aisle.DAIRY_REFRIGERATED),
            ("boneless skinless chicken thighs", Aisle.PROTEIN),
            ("salmon fillets", Aisle.PROTEIN),
            ("quinoa", Aisle.GRAINS_DRY_GOODS),
            ("brown lentils", Aisle.GRAINS_DRY_GOODS),
            ("mystery space condiment", Aisle.OTHER),
            ("", Aisle.OTHER),
        ],
    )
    def test_classify_aisle(self, name: str, expected_aisle: Aisle) -> None:
        assert classify_aisle(name) == expected_aisle
