"""Tests for ingredient_parser, aisle_classifier, and numeric/URL model validation."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from virtual_chef.aisle_classifier import classify_aisle
from virtual_chef.ingredient_parser import parse_ingredient
from virtual_chef.models import Aisle, Ingredient, PantryItem, PlanSelection, Recipe, ShoppingItem


class TestQuantityParsing:
    """Verify Section 5.2 quantity parsing order and edge cases."""

    @pytest.mark.parametrize(
        ("raw", "expected_qty", "expected_unit", "expected_name", "expected_notes"),
        [
            ("1 1/2 cups quinoa", 1.5, "cup", "quinoa", None),
            ("1½ tsp ground cumin", 1.5, "tsp", "ground cumin", None),
            ("1-1/2 pounds ground turkey", 1.5, "lb", "ground turkey", None),
            ("1-1/2 to 2 cups broth", 2.0, "cup", "broth", "range 1 1/2-2"),
            ("2-3 cloves garlic, minced", 3.0, "clove", "garlic", "range 2-3, minced"),
            ("2–3 tablespoons olive oil", 3.0, "tbsp", "olive oil", "range 2-3"),
            ("2 to 3 tbsp olive oil", 3.0, "tbsp", "olive oil", "range 2-3"),
            ("1/2 to 1 tsp red pepper flakes", 1.0, "tsp", "red pepper flakes", "range 1/2-1"),
            ("1/4-1/2 cup chopped cilantro", 0.5, "cup", "cilantro", "range 1/4-1/2, chopped"),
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
            ("1/0 cup water", None, None, "1/0 cup water", None),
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

    def test_multiword_fluid_ounce_aliases_and_of_stripping(self) -> None:
        for line in (
            "4 fl oz chicken broth",
            "4 fl oz of chicken broth",
            "4 fluid ounces chicken broth",
            "4 fluid ounces of chicken broth",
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

    def test_whole_unit_vs_compound_modifier(self) -> None:
        chicken = parse_ingredient("1 whole chicken")
        assert chicken.quantity == pytest.approx(1.0)
        assert chicken.unit == "whole"
        assert chicken.name == "chicken"

        tortillas = parse_ingredient("2 whole wheat tortillas")
        assert tortillas.quantity == pytest.approx(2.0)
        assert tortillas.unit is None
        assert tortillas.name == "whole wheat tortillas"

        buns = parse_ingredient("4 whole grain buns")
        assert buns.quantity == pytest.approx(4.0)
        assert buns.unit is None
        assert buns.name == "whole grain buns"


class TestNotesAndEdgeCases:
    """Verify parenthetical container sizes, pre-comma parens, prep stripping, HTML tags/entities, and alternatives."""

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

    def test_pre_comma_parentheticals_and_commas_inside_parens(self) -> None:
        tomatoes = parse_ingredient("1 can diced tomatoes (14.5 oz), drained")
        assert tomatoes.quantity == pytest.approx(1.0)
        assert tomatoes.unit == "can"
        assert tomatoes.name == "diced tomatoes"
        assert tomatoes.notes == "14.5 oz, drained"

        chicken = parse_ingredient("2 chicken breasts (about 1 lb), diced")
        assert chicken.quantity == pytest.approx(2.0)
        assert chicken.unit is None
        assert chicken.name == "chicken breasts"
        assert chicken.notes == "about 1 lb, diced"

        fire_roasted = parse_ingredient("1 can tomatoes (fire-roasted, no salt), drained")
        assert fire_roasted.quantity == pytest.approx(1.0)
        assert fire_roasted.unit == "can"
        assert fire_roasted.name == "tomatoes"
        assert fire_roasted.notes == "fire-roasted, no salt, drained"

    def test_nested_and_double_parentheticals(self) -> None:
        lemon = parse_ingredient("1 lemon ( juiced (about 3 tablespoons))")
        assert lemon.quantity == pytest.approx(1.0)
        assert lemon.unit is None
        assert lemon.name == "lemon"
        assert lemon.notes == "juiced (about 3 tablespoons)"

        cream = parse_ingredient("4 ounces Heavy Cream ((use full-fat coconut milk if dairy free))")
        assert cream.quantity == pytest.approx(4.0)
        assert cream.unit == "oz"
        assert cream.name == "heavy cream"
        assert cream.notes == "use full-fat coconut milk if dairy free"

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

    def test_html_entities_and_tags_preserve_word_boundaries(self) -> None:
        parsed = parse_ingredient("1 &frac12; cups Frank&#x27;s hot sauce &amp; butter")
        assert parsed.raw == "1 ½ cups Frank's hot sauce & butter"
        assert parsed.quantity == pytest.approx(1.5)
        assert parsed.unit == "cup"
        assert parsed.name == "frank's hot sauce & butter"

        tagged = parse_ingredient("1 cup<b>chopped</b>onion")
        assert tagged.raw == "1 cup chopped onion"
        assert tagged.quantity == pytest.approx(1.0)
        assert tagged.unit == "cup"
        assert tagged.name == "onion"
        assert tagged.notes == "chopped"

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
            ("sun dried tomato halves", Aisle.CANNED_JARRED),
            ("low-sodium chicken broth", Aisle.CANNED_JARRED),
            ("coconut milk", Aisle.CANNED_JARRED),
            ("chickpeas", Aisle.CANNED_JARRED),
            ("garlic powder", Aisle.SPICES_OILS),
            ("extra virgin olive oil", Aisle.SPICES_OILS),
            ("dried oregano", Aisle.SPICES_OILS),
            ("ground cloves", Aisle.SPICES_OILS),
            ("dijon mustard", Aisle.SPICES_OILS),
            ("freshly cracked pepper", Aisle.SPICES_OILS),
            ("garlic clove", Aisle.PRODUCE),
            ("garlic cloves", Aisle.PRODUCE),
            ("mustard greens", Aisle.PRODUCE),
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


class TestModelValidation:
    """Verify finite-number, non-boolean, and URL port guards on Pydantic models."""

    @pytest.mark.parametrize("bad_value", [float("nan"), float("inf"), float("-inf"), 0, -1])
    def test_ingredient_rejects_non_finite_or_non_positive_quantity(self, bad_value: float) -> None:
        with pytest.raises(ValidationError):
            Ingredient(raw="1 cup rice", quantity=bad_value, name="rice")

    def test_models_reject_booleans_for_numeric_fields(self) -> None:
        with pytest.raises(ValidationError):
            Ingredient.model_validate({"raw": "1 cup rice", "quantity": True, "name": "rice"})

        with pytest.raises(ValidationError):
            Recipe.model_validate({"title": "Test", "source_url": "https://example.com/r", "servings": True})

        with pytest.raises(ValidationError):
            Recipe.model_validate({"title": "Test", "source_url": "https://example.com/r", "prep_time_min": False})

        recipe = Recipe(title="Test", source_url="https://example.com/r", servings=4)
        with pytest.raises(ValidationError):
            PlanSelection.model_validate({"recipe": recipe.model_dump(), "target_servings": True})

        with pytest.raises(ValidationError):
            PlanSelection(recipe=recipe, target_servings=float("nan"))

        with pytest.raises(ValidationError):
            ShoppingItem(name="rice", quantity=float("inf"), aisle=Aisle.GRAINS_DRY_GOODS, display="Rice")

    def test_recipe_rejects_out_of_range_port(self) -> None:
        with pytest.raises(ValidationError):
            Recipe(title="Bad Port", source_url="https://example.com:99999/recipe")

    def test_pantry_item_quantity_and_unit_validation(self) -> None:
        binary = PantryItem(item="olive oil", aisle=Aisle.SPICES_OILS)
        assert binary.quantity is None
        assert binary.unit is None

        quantified = PantryItem(item="quinoa", quantity=1.5, unit=" cup ")
        assert quantified.quantity == pytest.approx(1.5)
        assert quantified.unit == "cup"

        zero_stock = PantryItem(item="quinoa", quantity=0, unit="   ")
        assert zero_stock.quantity == pytest.approx(0.0)
        assert zero_stock.unit is None

        for bad in (-1.0, float("nan"), float("inf"), float("-inf")):
            with pytest.raises(ValidationError):
                PantryItem(item="quinoa", quantity=bad, unit="cup")

        with pytest.raises(ValidationError):
            PantryItem.model_validate({"item": "quinoa", "quantity": True, "unit": "cup"})
