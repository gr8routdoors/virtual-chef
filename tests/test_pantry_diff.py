"""Unit, integration, and CLI tests for pantry_diff and `virtual-chef plan-diff`."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from virtual_chef.cli import main
from virtual_chef.jsonld_parser import extract_recipe_from_html
from virtual_chef.models import (
    Aisle,
    ErrorCode,
    ErrorPayload,
    Ingredient,
    PantryItem,
    PlanDiffInput,
    PlanDiffOutput,
    PlanSelection,
    Recipe,
)
from virtual_chef.pantry_diff import compute_plan_diff, format_display, match_pantry_item

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _make_recipe(
    title: str,
    ingredients: list[Ingredient],
    *,
    servings: int | float | None = 4,
    url: str = "https://example.com/recipe",
) -> Recipe:
    return Recipe(
        title=title,
        source_url=url,
        servings=servings,
        ingredients=ingredients,
    )


class TestServingScaling:
    """Verify scaling up, scaling down, null target_servings, and null recipe.servings warning."""

    def test_scale_up_and_scale_down(self) -> None:
        recipe = _make_recipe(
            "Lemon Chicken",
            [
                Ingredient(
                    raw="1.5 lb chicken breast", quantity=1.5, unit="lb", name="chicken breast", aisle=Aisle.PROTEIN
                ),
                Ingredient(raw="2 lemons", quantity=2.0, unit=None, name="lemons", aisle=Aisle.PRODUCE),
                Ingredient(raw="black pepper", quantity=None, unit=None, name="black pepper", aisle=Aisle.SPICES_OILS),
            ],
            servings=4,
        )

        # Scale up 4 -> 6 (1.5x)
        up = compute_plan_diff(PlanDiffInput(selections=[PlanSelection(recipe=recipe, target_servings=6)]))
        assert up.warnings == []
        by_name_up = {item.name: item for item in up.items}
        assert by_name_up["chicken breast"].quantity == pytest.approx(2.25)
        assert by_name_up["chicken breast"].unit == "lb"
        assert by_name_up["chicken breast"].display == "Chicken breast — 2.25 lb"
        assert by_name_up["lemon"].quantity == pytest.approx(3.0)
        assert by_name_up["lemon"].display == "Lemon — 3"
        assert by_name_up["black pepper"].quantity is None
        assert by_name_up["black pepper"].display == "Black pepper"

        # Scale down 4 -> 2 (0.5x)
        down = compute_plan_diff(PlanDiffInput(selections=[PlanSelection(recipe=recipe, target_servings=2)]))
        assert down.warnings == []
        by_name_down = {item.name: item for item in down.items}
        assert by_name_down["chicken breast"].quantity == pytest.approx(0.75)
        assert by_name_down["lemon"].quantity == pytest.approx(1.0)

    def test_null_servings_with_target_emits_warning_and_uses_factor_one(self) -> None:
        recipe = _make_recipe(
            "Mystery Bowl",
            [Ingredient(raw="2 cups quinoa", quantity=2.0, unit="cup", name="quinoa", aisle=Aisle.GRAINS_DRY_GOODS)],
            servings=None,
        )
        output = compute_plan_diff(PlanDiffInput(selections=[PlanSelection(recipe=recipe, target_servings=8)]))
        assert len(output.items) == 1
        assert output.items[0].quantity == pytest.approx(2.0)
        assert output.items[0].unit == "cup"
        assert len(output.warnings) == 1
        assert "Mystery Bowl" in output.warnings[0]
        assert "1.0" in output.warnings[0]

    def test_null_target_servings_uses_factor_one_without_warning(self) -> None:
        recipe = _make_recipe(
            "Unscaled Salad",
            [Ingredient(raw="2 cups arugula", quantity=2.0, unit="cup", name="arugula", aisle=Aisle.PRODUCE)],
            servings=None,
        )
        output = compute_plan_diff(PlanDiffInput(selections=[PlanSelection(recipe=recipe, target_servings=None)]))
        assert output.warnings == []
        assert output.items[0].quantity == pytest.approx(2.0)


class TestMergingAndIncompatibleDimensions:
    """Verify same-dimension merges, cross-system merges, incompatible rows, and sized containers."""

    def test_same_dimension_merges_across_recipes(self) -> None:
        r1 = _make_recipe(
            "Sheet Pan Chicken",
            [
                Ingredient(raw="2 tsp cumin", quantity=2.0, unit="tsp", name="cumin", aisle=Aisle.SPICES_OILS),
                Ingredient(
                    raw="12 oz chicken thighs", quantity=12.0, unit="oz", name="chicken thighs", aisle=Aisle.PROTEIN
                ),
                Ingredient(
                    raw="12 tbsp broth", quantity=12.0, unit="tbsp", name="vegetable broth", aisle=Aisle.CANNED_JARRED
                ),
                Ingredient(raw="1 lemon", quantity=1.0, unit=None, name="lemon", aisle=Aisle.PRODUCE),
            ],
        )
        r2 = _make_recipe(
            "Chickpea Skillet",
            [
                Ingredient(raw="1 tsp cumin", quantity=1.0, unit="tsp", name="cumin", aisle=Aisle.SPICES_OILS),
                Ingredient(
                    raw="1.5 lb chicken thigh", quantity=1.5, unit="lb", name="chicken thigh", aisle=Aisle.PROTEIN
                ),
                Ingredient(
                    raw="4 tbsp broth", quantity=4.0, unit="tbsp", name="vegetable broth", aisle=Aisle.CANNED_JARRED
                ),
                Ingredient(raw="2 lemons", quantity=2.0, unit=None, name="lemons", aisle=Aisle.PRODUCE),
            ],
        )
        output = compute_plan_diff(PlanDiffInput(selections=[PlanSelection(recipe=r1), PlanSelection(recipe=r2)]))
        assert output.warnings == []
        by_name = {item.name: item for item in output.items}

        # 2 tsp + 1 tsp = 3 tsp -> 1 tbsp
        assert by_name["cumin"].quantity == pytest.approx(1.0)
        assert by_name["cumin"].unit == "tbsp"
        assert by_name["cumin"].sources == ["Sheet Pan Chicken", "Chickpea Skillet"]

        # 12 oz + 1.5 lb = 2.25 lb
        assert by_name["chicken thigh"].quantity == pytest.approx(2.25)
        assert by_name["chicken thigh"].unit == "lb"
        assert by_name["chicken thigh"].display == "Chicken thigh — 2.25 lb"

        # 12 tbsp + 4 tbsp = 16 tbsp -> 1 cup
        assert by_name["vegetable broth"].quantity == pytest.approx(1.0)
        assert by_name["vegetable broth"].unit == "cup"

        # 1 lemon + 2 lemons -> 3 lemon
        assert by_name["lemon"].quantity == pytest.approx(3.0)
        assert by_name["lemon"].unit is None
        assert by_name["lemon"].display == "Lemon — 3"

    def test_cross_system_us_plus_metric_merge(self) -> None:
        r1 = _make_recipe(
            "US Recipe",
            [Ingredient(raw="8 oz tofu", quantity=8.0, unit="oz", name="tofu", aisle=Aisle.PROTEIN)],
        )
        r2 = _make_recipe(
            "Metric Recipe",
            [Ingredient(raw="250 g tofu", quantity=250.0, unit="g", name="tofu", aisle=Aisle.PROTEIN)],
        )
        output = compute_plan_diff(PlanDiffInput(selections=[PlanSelection(recipe=r1), PlanSelection(recipe=r2)]))
        assert output.warnings == []
        assert len(output.items) == 1
        assert output.items[0].quantity == pytest.approx(1.05)
        assert output.items[0].unit == "lb"
        assert output.items[0].display == "Tofu — 1.05 lb"

    def test_incompatible_dimensions_preserved_with_warning(self) -> None:
        r1 = _make_recipe(
            "Taco Bowl",
            [Ingredient(raw="1 bunch cilantro", quantity=1.0, unit="bunch", name="cilantro", aisle=Aisle.PRODUCE)],
        )
        r2 = _make_recipe(
            "Curry",
            [Ingredient(raw="2 tbsp cilantro", quantity=2.0, unit="tbsp", name="cilantro", aisle=Aisle.PRODUCE)],
        )
        output = compute_plan_diff(PlanDiffInput(selections=[PlanSelection(recipe=r1), PlanSelection(recipe=r2)]))
        assert len(output.items) == 2
        units = {(item.unit, item.quantity) for item in output.items}
        assert units == {("bunch", 1.0), ("tbsp", 2.0)}
        assert len(output.warnings) == 1
        assert "cilantro" in output.warnings[0]

    def test_sized_container_cans_merge_same_size_and_warn_on_mismatched_sizes(self) -> None:
        r1 = _make_recipe(
            "Chili",
            [
                Ingredient(
                    raw="1 (14.5 oz) can diced tomatoes",
                    quantity=1.0,
                    unit="can",
                    name="diced tomatoes",
                    notes="14.5 oz",
                    aisle=Aisle.CANNED_JARRED,
                )
            ],
        )
        r2_same = _make_recipe(
            "Soup",
            [
                Ingredient(
                    raw="1 (14.5-ounce) can diced tomatoes",
                    quantity=1.0,
                    unit="can",
                    name="diced tomatoes",
                    notes="14.5-ounce",
                    aisle=Aisle.CANNED_JARRED,
                )
            ],
        )
        same_out = compute_plan_diff(
            PlanDiffInput(selections=[PlanSelection(recipe=r1), PlanSelection(recipe=r2_same)])
        )
        assert same_out.warnings == []
        assert len(same_out.items) == 1
        assert same_out.items[0].quantity == pytest.approx(2.0)
        assert same_out.items[0].unit == "can"

        r2_diff = _make_recipe(
            "Marinara",
            [
                Ingredient(
                    raw="1 (28 oz) can diced tomatoes",
                    quantity=1.0,
                    unit="can",
                    name="diced tomatoes",
                    notes="28 oz",
                    aisle=Aisle.CANNED_JARRED,
                )
            ],
        )
        diff_out = compute_plan_diff(
            PlanDiffInput(selections=[PlanSelection(recipe=r1), PlanSelection(recipe=r2_diff)])
        )
        assert len(diff_out.items) == 2
        assert len(diff_out.warnings) == 1
        assert "14.5 oz can" in diff_out.warnings[0]
        assert "28 oz can" in diff_out.warnings[0]


class TestPantrySubtractionGuards:
    """Verify exact + allowlisted prefix matching and strict false-positive prevention (Section 5.4)."""

    def test_pantry_matches_and_false_positive_guards(self) -> None:
        recipe = _make_recipe(
            "Mediterranean Skillet",
            [
                Ingredient(
                    raw="2 tbsp extra virgin olive oil",
                    quantity=2.0,
                    unit="tbsp",
                    name="extra virgin olive oil",
                    aisle=Aisle.SPICES_OILS,
                ),
                Ingredient(
                    raw="1 tsp kosher salt",
                    quantity=1.0,
                    unit="tsp",
                    name="kosher salt",
                    aisle=Aisle.SPICES_OILS,
                ),
                Ingredient(
                    raw="2 tbsp salted butter",
                    quantity=2.0,
                    unit="tbsp",
                    name="salted butter",
                    aisle=Aisle.DAIRY_REFRIGERATED,
                ),
                Ingredient(
                    raw="1 tsp garlic powder",
                    quantity=1.0,
                    unit="tsp",
                    name="garlic powder",
                    aisle=Aisle.SPICES_OILS,
                ),
                Ingredient(
                    raw="3 cloves garlic",
                    quantity=3.0,
                    unit="clove",
                    name="garlic",
                    aisle=Aisle.PRODUCE,
                ),
                Ingredient(
                    raw="2 tbsp fresh oregano",
                    quantity=2.0,
                    unit="tbsp",
                    name="fresh oregano",
                    aisle=Aisle.PRODUCE,
                ),
                Ingredient(
                    raw="2 cups low-sodium chicken broth",
                    quantity=2.0,
                    unit="cup",
                    name="low-sodium chicken broth",
                    aisle=Aisle.CANNED_JARRED,
                ),
                Ingredient(
                    raw="2 tbsp unsalted butter",
                    quantity=2.0,
                    unit="tbsp",
                    name="unsalted butter",
                    aisle=Aisle.DAIRY_REFRIGERATED,
                ),
            ],
        )

        pantry = [
            PantryItem(item="olive oil", aisle=Aisle.SPICES_OILS),
            PantryItem(item="salt", aisle=Aisle.SPICES_OILS),
            PantryItem(item="garlic", aisle=Aisle.PRODUCE),
            PantryItem(item="dried oregano", aisle=Aisle.SPICES_OILS),
            PantryItem(item="chicken broth", aisle=Aisle.CANNED_JARRED),
            PantryItem(item="butter", aisle=Aisle.DAIRY_REFRIGERATED),
        ]

        output = compute_plan_diff(PlanDiffInput(selections=[PlanSelection(recipe=recipe)], pantry_in_stock=pantry))

        bought_names = {item.name for item in output.items}
        excluded_map = {ex.name: ex for ex in output.excluded_pantry}

        # Must be EXCLUDED (exact or allowlisted prefix):
        assert "extra virgin olive oil" in excluded_map
        assert excluded_map["extra virgin olive oil"].matched_pantry_item == "olive oil"
        assert excluded_map["extra virgin olive oil"].sources == ["Mediterranean Skillet"]

        assert "kosher salt" in excluded_map
        assert excluded_map["kosher salt"].matched_pantry_item == "salt"

        assert "garlic" in excluded_map
        assert excluded_map["garlic"].matched_pantry_item == "garlic"

        assert "low-sodium chicken broth" in excluded_map
        assert excluded_map["low-sodium chicken broth"].matched_pantry_item == "chicken broth"

        assert "unsalted butter" in excluded_map
        assert excluded_map["unsalted butter"].matched_pantry_item == "butter"

        # Must NOT be excluded (false-positive guards):
        assert "salted butter" in bought_names
        assert "garlic powder" in bought_names
        assert "fresh oregano" in bought_names

    def test_garlic_powder_in_pantry_does_not_exclude_fresh_garlic(self) -> None:
        recipe = _make_recipe(
            "Roast Veggies",
            [Ingredient(raw="4 cloves garlic", quantity=4.0, unit="clove", name="garlic", aisle=Aisle.PRODUCE)],
        )
        output = compute_plan_diff(
            PlanDiffInput(
                selections=[PlanSelection(recipe=recipe)],
                pantry_in_stock=[PantryItem(item="garlic powder", aisle=Aisle.SPICES_OILS)],
            )
        )
        assert output.excluded_pantry == []
        assert len(output.items) == 1
        assert output.items[0].name == "garlic"

    def test_match_pantry_item_normalizes_direct_library_calls(self) -> None:
        lookup = {"olive oil": "olive oil", "salt": "salt"}
        assert match_pantry_item("  Extra Virgin Olive Oil  ", lookup) == "olive oil"
        assert match_pantry_item("Kosher Salt", lookup) == "salt"
        assert match_pantry_item("Salted Butter", lookup) is None
        assert match_pantry_item("   ", lookup) is None

    def test_near_miss_false_positive_guards(self) -> None:
        recipe = _make_recipe(
            "Guardrail Stir Fry",
            [
                Ingredient(
                    raw="2 tbsp unsalted butter",
                    quantity=2.0,
                    unit="tbsp",
                    name="unsalted butter",
                    aisle=Aisle.DAIRY_REFRIGERATED,
                ),
                Ingredient(
                    raw="2 tbsp cornstarch",
                    quantity=2.0,
                    unit="tbsp",
                    name="cornstarch",
                    aisle=Aisle.GRAINS_DRY_GOODS,
                ),
                Ingredient(
                    raw="1 red bell pepper",
                    quantity=1.0,
                    unit=None,
                    name="bell pepper",
                    aisle=Aisle.PRODUCE,
                ),
                Ingredient(
                    raw="1 tsp black pepper",
                    quantity=1.0,
                    unit="tsp",
                    name="black pepper",
                    aisle=Aisle.SPICES_OILS,
                ),
            ],
        )
        pantry = [
            PantryItem(item="salt", aisle=Aisle.SPICES_OILS),
            PantryItem(item="corn", aisle=Aisle.FROZEN, quantity=2.0, unit="cup"),
            PantryItem(item="pepper", aisle=Aisle.SPICES_OILS),
        ]

        output = compute_plan_diff(PlanDiffInput(selections=[PlanSelection(recipe=recipe)], pantry_in_stock=pantry))
        assert output.excluded_pantry == []
        assert output.warnings == []
        assert {item.name for item in output.items} == {
            "unsalted butter",
            "cornstarch",
            "bell pepper",
            "black pepper",
        }

        # Pantry "black pepper" excludes "ground black pepper" but never "bell pepper"
        pepper_recipe = _make_recipe(
            "Pepper Check",
            [
                Ingredient(raw="1 bell pepper", quantity=1.0, unit=None, name="bell pepper", aisle=Aisle.PRODUCE),
                Ingredient(
                    raw="1 tsp ground black pepper",
                    quantity=1.0,
                    unit="tsp",
                    name="ground black pepper",
                    aisle=Aisle.SPICES_OILS,
                ),
            ],
        )
        pepper_out = compute_plan_diff(
            PlanDiffInput(
                selections=[PlanSelection(recipe=pepper_recipe)],
                pantry_in_stock=[PantryItem(item="black pepper", aisle=Aisle.SPICES_OILS)],
            )
        )
        assert [item.name for item in pepper_out.items] == ["bell pepper"]
        assert [(ex.name, ex.matched_pantry_item) for ex in pepper_out.excluded_pantry] == [
            ("ground black pepper", "black pepper")
        ]


class TestQuantifiedPantrySubtraction:
    """Verify PR #3 optional quantity/unit pantry subtraction, full coverage, and mismatch warnings."""

    def test_exact_subtraction_with_shortage_volume_weight_and_count(self) -> None:
        r1 = _make_recipe(
            "Broth Soup",
            [
                Ingredient(raw="1 cup chicken broth", quantity=1.0, unit="cup", name="chicken broth"),
                Ingredient(raw="1.5 lb ground turkey", quantity=1.5, unit="lb", name="ground turkey"),
                Ingredient(raw="500 g brown rice", quantity=500.0, unit="g", name="brown rice"),
                Ingredient(raw="2 cans chickpeas", quantity=2.0, unit="can", name="chickpeas"),
                Ingredient(raw="1 tsp kosher salt", quantity=1.0, unit="tsp", name="kosher salt"),
            ],
        )
        r2 = _make_recipe(
            "Grain Bowl",
            [
                Ingredient(raw="1.5 cups chicken broth", quantity=1.5, unit="cup", name="chicken broth"),
                Ingredient(raw="1 can chickpeas", quantity=1.0, unit="can", name="chickpeas"),
            ],
        )
        pantry = [
            # Volume-to-volume (cross-unit: 8 tbsp = 0.5 cup subtracted from 2.5 cup -> 2 cup)
            PantryItem(item="chicken broth", aisle=Aisle.CANNED_JARRED, quantity=8.0, unit="tbsp"),
            # Weight-to-weight (cross-unit: 8 oz = 0.5 lb subtracted from 1.5 lb -> 1 lb)
            PantryItem(item="ground turkey", aisle=Aisle.PROTEIN, quantity=8.0, unit="oz"),
            # All-metric weight (200 g subtracted from 500 g -> 300 g)
            PantryItem(item="brown rice", aisle=Aisle.GRAINS_DRY_GOODS, quantity=200.0, unit="g"),
            # Count-to-count (1 can subtracted from 3 cans -> 2 can)
            PantryItem(item="chickpeas", aisle=Aisle.CANNED_JARRED, quantity=1.0, unit="can"),
            # Binary spice exclusion (quantity=None)
            PantryItem(item="salt", aisle=Aisle.SPICES_OILS),
        ]

        output = compute_plan_diff(
            PlanDiffInput(
                selections=[PlanSelection(recipe=r1), PlanSelection(recipe=r2)],
                pantry_in_stock=pantry,
            )
        )
        assert output.warnings == []
        assert [(ex.name, ex.matched_pantry_item) for ex in output.excluded_pantry] == [("kosher salt", "salt")]

        by_name = {item.name: item for item in output.items}
        assert by_name["chicken broth"].quantity == pytest.approx(2.0)
        assert by_name["chicken broth"].unit == "cup"
        assert by_name["chicken broth"].sources == ["Broth Soup", "Grain Bowl"]
        assert by_name["chicken broth"].display == "Chicken broth — 2 cup"

        assert by_name["ground turkey"].quantity == pytest.approx(1.0)
        assert by_name["ground turkey"].unit == "lb"
        assert by_name["ground turkey"].display == "Ground turkey — 1 lb"

        assert by_name["brown rice"].quantity == pytest.approx(300.0)
        assert by_name["brown rice"].unit == "g"
        assert by_name["brown rice"].display == "Brown rice — 300 g"

        assert by_name["chickpea"].quantity == pytest.approx(2.0)
        assert by_name["chickpea"].unit == "can"
        assert by_name["chickpea"].sources == ["Broth Soup", "Grain Bowl"]

    def test_full_coverage_excludes_into_excluded_pantry(self) -> None:
        recipe = _make_recipe(
            "Simple Pasta",
            [
                # Exact cross-unit coverage: 3 tsp (14.78676 ml) covers 1 tbsp (14.7868 ml)
                Ingredient(
                    raw="1 tbsp extra virgin olive oil", quantity=1.0, unit="tbsp", name="extra virgin olive oil"
                ),
                # Excess stock coverage: 1 lb covers 8 oz
                Ingredient(raw="8 oz whole wheat pasta", quantity=8.0, unit="oz", name="whole wheat pasta"),
            ],
        )
        pantry = [
            PantryItem(item="olive oil", aisle=Aisle.SPICES_OILS, quantity=3.0, unit="tsp"),
            PantryItem(item="whole wheat pasta", aisle=Aisle.GRAINS_DRY_GOODS, quantity=1.0, unit="lb"),
        ]

        output = compute_plan_diff(PlanDiffInput(selections=[PlanSelection(recipe=recipe)], pantry_in_stock=pantry))
        assert output.items == []
        assert output.warnings == []
        assert [(ex.name, ex.matched_pantry_item, ex.sources) for ex in output.excluded_pantry] == [
            ("extra virgin olive oil", "olive oil", ["Simple Pasta"]),
            ("whole wheat pasta", "whole wheat pasta", ["Simple Pasta"]),
        ]

    def test_shared_quantified_pantry_budget_prioritizes_exact_match_before_prefix(self) -> None:
        r1 = _make_recipe(
            "Salad",
            [Ingredient(raw="3 tbsp extra virgin olive oil", quantity=3.0, unit="tbsp", name="extra virgin olive oil")],
        )
        r2 = _make_recipe(
            "Roast",
            [Ingredient(raw="3 tbsp olive oil", quantity=3.0, unit="tbsp", name="olive oil")],
        )
        pantry = [PantryItem(item="olive oil", aisle=Aisle.SPICES_OILS, quantity=4.0, unit="tbsp")]

        output = compute_plan_diff(
            PlanDiffInput(selections=[PlanSelection(recipe=r1), PlanSelection(recipe=r2)], pantry_in_stock=pantry)
        )
        assert output.warnings == []
        # Exact match "olive oil" (3 tbsp) is satisfied first, leaving 1 tbsp for prefix match "extra virgin olive oil"
        assert [(ex.name, ex.matched_pantry_item) for ex in output.excluded_pantry] == [("olive oil", "olive oil")]
        assert len(output.items) == 1
        assert output.items[0].name == "extra virgin olive oil"
        assert output.items[0].quantity == pytest.approx(2.0)
        assert output.items[0].unit == "tbsp"

    def test_zero_quantity_pantry_items_do_not_emit_spurious_mismatch_warnings(self) -> None:
        recipe = _make_recipe(
            "Grain Bowl",
            [
                Ingredient(raw="2 cups quinoa", quantity=2.0, unit="cup", name="quinoa"),
                Ingredient(raw="1 cup brown rice", quantity=1.0, unit="cup", name="brown rice"),
            ],
        )
        pantry = [
            PantryItem(item="quinoa", aisle=Aisle.GRAINS_DRY_GOODS, quantity=0.0, unit=None),
            PantryItem(item="brown rice", aisle=Aisle.GRAINS_DRY_GOODS, quantity=0.0, unit="oz"),
        ]
        output = compute_plan_diff(PlanDiffInput(selections=[PlanSelection(recipe=recipe)], pantry_in_stock=pantry))
        assert output.warnings == []
        assert output.excluded_pantry == []
        by_name = {item.name: item for item in output.items}
        assert by_name["quinoa"].quantity == pytest.approx(2.0)
        assert by_name["quinoa"].unit == "cup"
        assert by_name["brown rice"].quantity == pytest.approx(1.0)
        assert by_name["brown rice"].unit == "cup"

    def test_small_us_subtraction_remainders_step_down_to_readable_units(self) -> None:
        recipe = _make_recipe(
            "Precision Soup",
            [
                Ingredient(raw="1 cup chicken broth", quantity=1.0, unit="cup", name="chicken broth"),
                Ingredient(raw="1 cup vegetable broth", quantity=1.0, unit="cup", name="vegetable broth"),
                Ingredient(raw="1 lb chicken breast", quantity=1.0, unit="lb", name="chicken breast"),
                Ingredient(raw="1 cup quinoa", quantity=1.0, unit="cup", name="quinoa"),
            ],
        )
        pantry = [
            # 1 cup (236.588 ml) - 15.99 tbsp (236.4409 ml) -> ~0.03 tsp (not 0.0006 cup)
            PantryItem(item="chicken broth", aisle=Aisle.CANNED_JARRED, quantity=15.99, unit="tbsp"),
            # 1 cup - 14 tbsp -> 2 tbsp
            PantryItem(item="vegetable broth", aisle=Aisle.CANNED_JARRED, quantity=14.0, unit="tbsp"),
            # 1 lb - 14 oz -> 2 oz
            PantryItem(item="chicken breast", aisle=Aisle.PROTEIN, quantity=14.0, unit="oz"),
            # 1 cup - 0.5 cup -> stays 0.5 cup
            PantryItem(item="quinoa", aisle=Aisle.GRAINS_DRY_GOODS, quantity=0.5, unit="cup"),
        ]
        output = compute_plan_diff(PlanDiffInput(selections=[PlanSelection(recipe=recipe)], pantry_in_stock=pantry))
        assert output.warnings == []
        by_name = {item.name: item for item in output.items}
        assert by_name["chicken broth"].unit == "tsp"
        assert by_name["chicken broth"].quantity == pytest.approx(0.03)
        assert by_name["vegetable broth"].unit == "tbsp"
        assert by_name["vegetable broth"].quantity == pytest.approx(2.0)
        assert by_name["chicken breast"].unit == "oz"
        assert by_name["chicken breast"].quantity == pytest.approx(2.0)
        assert by_name["quinoa"].unit == "cup"
        assert by_name["quinoa"].quantity == pytest.approx(0.5)

    def test_dimension_mismatch_keeps_item_and_emits_warning(self) -> None:
        recipe = _make_recipe(
            "Quinoa Salad",
            [
                Ingredient(raw="2 cups quinoa", quantity=2.0, unit="cup", name="quinoa"),
                Ingredient(raw="2 tbsp cilantro", quantity=2.0, unit="tbsp", name="cilantro"),
                Ingredient(raw="olive oil to taste", quantity=None, unit=None, name="olive oil"),
            ],
        )
        pantry = [
            # Weight vs volume mismatch
            PantryItem(item="quinoa", aisle=Aisle.GRAINS_DRY_GOODS, quantity=8.0, unit="oz"),
            # Count vs volume mismatch
            PantryItem(item="cilantro", aisle=Aisle.PRODUCE, quantity=1.0, unit="bunch"),
            # Quantified pantry vs unquantified recipe need
            PantryItem(item="olive oil", aisle=Aisle.SPICES_OILS, quantity=1.0, unit="cup"),
        ]

        output = compute_plan_diff(PlanDiffInput(selections=[PlanSelection(recipe=recipe)], pantry_in_stock=pantry))
        assert output.excluded_pantry == []
        by_name = {item.name: item for item in output.items}
        assert by_name["quinoa"].quantity == pytest.approx(2.0)
        assert by_name["quinoa"].unit == "cup"
        assert by_name["cilantro"].quantity == pytest.approx(2.0)
        assert by_name["cilantro"].unit == "tbsp"
        assert by_name["olive oil"].quantity is None

        assert len(output.warnings) == 3
        assert any("quinoa" in w and "8 oz" in w and "cup" in w for w in output.warnings)
        assert any("cilantro" in w and "1 bunch" in w and "tbsp" in w for w in output.warnings)
        assert any("olive oil" in w and "unquantified" in w for w in output.warnings)

    def test_cli_plan_diff_with_quantified_pantry_subtraction(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        recipe = _make_recipe(
            "Chicken Broth Rice",
            [
                Ingredient(raw="2 cups chicken broth", quantity=2.0, unit="cup", name="chicken broth"),
                Ingredient(raw="1 tsp kosher salt", quantity=1.0, unit="tsp", name="kosher salt"),
            ],
            servings=4,
        )
        plan_input = PlanDiffInput(
            selections=[PlanSelection(recipe=recipe, target_servings=4)],
            pantry_in_stock=[
                PantryItem(item="chicken broth", aisle=Aisle.CANNED_JARRED, quantity=0.5, unit="cup"),
                PantryItem(item="salt", aisle=Aisle.SPICES_OILS),
            ],
        )
        monkeypatch.setattr("sys.stdin", io.StringIO(plan_input.model_dump_json()))
        exit_code = main(["plan-diff"])
        captured = capsys.readouterr()
        assert exit_code == 0
        assert captured.err == ""
        parsed = PlanDiffOutput.model_validate_json(captured.out)
        assert len(parsed.items) == 1
        assert parsed.items[0].display == "Chicken broth — 1.5 cup"
        assert [(ex.name, ex.matched_pantry_item) for ex in parsed.excluded_pantry] == [("kosher salt", "salt")]


class TestDisplayAndCanonicalAisleSort:
    """Verify Section 5.6 display formatting and canonical aisle ordering."""

    def test_omitted_aisle_plural_ingredients_classify_before_singularization(self) -> None:
        recipe = _make_recipe(
            "Pantry Chili",
            [
                Ingredient(raw="1 can diced tomatoes", quantity=1.0, unit="can", name="diced tomatoes"),
                Ingredient(raw="1 can chickpeas", quantity=1.0, unit="can", name="chickpeas"),
                Ingredient(raw="1 can black beans", quantity=1.0, unit="can", name="black beans"),
                Ingredient(raw="1/2 cup sliced almonds", quantity=0.5, unit="cup", name="sliced almonds"),
                Ingredient(raw="1 tsp red pepper flakes", quantity=1.0, unit="tsp", name="red pepper flakes"),
            ],
        )
        output = compute_plan_diff(PlanDiffInput(selections=[PlanSelection(recipe=recipe)]))
        by_name = {item.name: item.aisle for item in output.items}
        assert by_name == {
            "diced tomato": Aisle.CANNED_JARRED,
            "chickpea": Aisle.CANNED_JARRED,
            "black bean": Aisle.CANNED_JARRED,
            "sliced almond": Aisle.GRAINS_DRY_GOODS,
            "red pepper flake": Aisle.SPICES_OILS,
        }

    def test_format_display_all_variants(self) -> None:
        assert format_display("boneless skinless chicken thighs", 2.25, "lb") == (
            "Boneless skinless chicken thighs — 2.25 lb"
        )
        assert format_display("lemon", 2.0, None) == "Lemon — 2"
        assert format_display("black pepper", None, None) == "Black pepper"

    def test_canonical_aisle_sort_order_and_alphabetical_tiebreak(self) -> None:
        recipe = _make_recipe(
            "All Aisles Meal",
            [
                Ingredient(raw="mystery spice", quantity=None, unit=None, name="mystery spice", aisle=Aisle.OTHER),
                Ingredient(raw="1 tsp cumin", quantity=1.0, unit="tsp", name="cumin", aisle=Aisle.SPICES_OILS),
                Ingredient(raw="1 cup frozen peas", quantity=1.0, unit="cup", name="frozen peas", aisle=Aisle.FROZEN),
                Ingredient(
                    raw="1 can chickpeas", quantity=1.0, unit="can", name="chickpeas", aisle=Aisle.CANNED_JARRED
                ),
                Ingredient(raw="1 cup quinoa", quantity=1.0, unit="cup", name="quinoa", aisle=Aisle.GRAINS_DRY_GOODS),
                Ingredient(
                    raw="1 cup yogurt", quantity=1.0, unit="cup", name="greek yogurt", aisle=Aisle.DAIRY_REFRIGERATED
                ),
                Ingredient(raw="1 lb salmon", quantity=1.0, unit="lb", name="salmon", aisle=Aisle.PROTEIN),
                Ingredient(raw="1 zucchini", quantity=1.0, unit=None, name="zucchini", aisle=Aisle.PRODUCE),
                Ingredient(raw="1 avocado", quantity=1.0, unit=None, name="avocado", aisle=Aisle.PRODUCE),
            ],
        )
        output = compute_plan_diff(PlanDiffInput(selections=[PlanSelection(recipe=recipe)]))
        assert [(item.aisle, item.name) for item in output.items] == [
            (Aisle.PRODUCE, "avocado"),
            (Aisle.PRODUCE, "zucchini"),
            (Aisle.PROTEIN, "salmon"),
            (Aisle.DAIRY_REFRIGERATED, "greek yogurt"),
            (Aisle.GRAINS_DRY_GOODS, "quinoa"),
            (Aisle.CANNED_JARRED, "chickpea"),
            (Aisle.FROZEN, "frozen pea"),
            (Aisle.SPICES_OILS, "cumin"),
            (Aisle.OTHER, "mystery spice"),
        ]

    def test_end_to_end_offline_fixtures_into_plan_diff(self) -> None:
        r1 = extract_recipe_from_html(
            (FIXTURES_DIR / "downshiftology.html").read_text(encoding="utf-8"),
            source_url="https://downshiftology.com/recipes/greek-sheet-pan-chicken/",
        )
        r2 = extract_recipe_from_html(
            (FIXTURES_DIR / "mediterranean_dish.html").read_text(encoding="utf-8"),
            source_url="https://www.themediterraneandish.com/creamy-chickpeas-with-spinach-and-feta/",
        )
        plan_input = PlanDiffInput(
            selections=[
                PlanSelection(recipe=r1, target_servings=6),
                PlanSelection(recipe=r2, target_servings=4),
            ],
            pantry_in_stock=[
                PantryItem(item="olive oil", aisle=Aisle.SPICES_OILS),
                PantryItem(item="salt", aisle=Aisle.SPICES_OILS),
            ],
        )
        output = compute_plan_diff(plan_input)
        assert output.schema_version == "1.0"
        excluded_names = {ex.name for ex in output.excluded_pantry}
        assert "olive oil" in excluded_names
        assert "extra virgin olive oil" in excluded_names
        assert "kosher salt" in excluded_names
        # Both recipes use garlic cloves (4 + 4 = 8) and fresh parsley (2 tbsp + 0.25 cup = 6 tbsp)
        by_name = {item.name: item for item in output.items}
        assert by_name["garlic clove"].quantity == pytest.approx(8.0)
        assert by_name["garlic clove"].aisle == Aisle.PRODUCE
        assert by_name["fresh parsley"].quantity == pytest.approx(6.0)
        assert by_name["fresh parsley"].unit == "tbsp"


class TestCliPlanDiff:
    """End-to-end offline tests for `virtual-chef plan-diff` via --input and stdin."""

    def _sample_input(self) -> PlanDiffInput:
        recipe = _make_recipe(
            "Simple Bowl",
            [
                Ingredient(
                    raw="2 tbsp extra virgin olive oil",
                    quantity=2.0,
                    unit="tbsp",
                    name="extra virgin olive oil",
                    aisle=Aisle.SPICES_OILS,
                ),
                Ingredient(
                    raw="1 lb chicken breast", quantity=1.0, unit="lb", name="chicken breast", aisle=Aisle.PROTEIN
                ),
                Ingredient(raw="black pepper", quantity=None, unit=None, name="black pepper", aisle=Aisle.SPICES_OILS),
            ],
            servings=4,
        )
        return PlanDiffInput(
            selections=[PlanSelection(recipe=recipe, target_servings=8)],
            pantry_in_stock=[PantryItem(item="olive oil", aisle=Aisle.SPICES_OILS)],
        )

    def test_cli_plan_diff_with_input_file(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        in_file = tmp_path / "plan.json"
        in_file.write_text(self._sample_input().model_dump_json(), encoding="utf-8")

        exit_code = main(["plan-diff", "--input", str(in_file)])
        captured = capsys.readouterr()
        assert exit_code == 0
        assert captured.err == ""

        parsed = PlanDiffOutput.model_validate_json(captured.out)
        assert parsed.schema_version == "1.0"
        assert len(parsed.items) == 2
        assert parsed.items[0].display == "Chicken breast — 2 lb"
        assert parsed.items[1].display == "Black pepper"
        assert len(parsed.excluded_pantry) == 1
        assert parsed.excluded_pantry[0].matched_pantry_item == "olive oil"

        raw_dict = json.loads(captured.out)
        assert set(raw_dict.keys()) == {"schema_version", "items", "excluded_pantry", "warnings"}

    def test_cli_plan_diff_from_stdin(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setattr("sys.stdin", io.StringIO(self._sample_input().model_dump_json()))
        exit_code = main(["plan-diff"])
        captured = capsys.readouterr()
        assert exit_code == 0
        assert captured.err == ""

        parsed = PlanDiffOutput.model_validate_json(captured.out)
        assert parsed.items[0].quantity == pytest.approx(2.0)

    def test_cli_plan_diff_invalid_json_and_empty_stdin_emit_error_json(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setattr("sys.stdin", io.StringIO("{not valid json"))
        exit_code = main(["plan-diff"])
        captured = capsys.readouterr()
        assert exit_code == 1
        assert captured.out == ""
        payload = ErrorPayload.model_validate_json(captured.err)
        assert payload.error_code == ErrorCode.INVALID_INPUT

        monkeypatch.setattr("sys.stdin", io.StringIO("   "))
        exit_code_empty = main(["plan-diff"])
        captured_empty = capsys.readouterr()
        assert exit_code_empty == 1
        assert captured_empty.out == ""
        payload_empty = ErrorPayload.model_validate_json(captured_empty.err)
        assert payload_empty.error_code == ErrorCode.INVALID_INPUT

    def test_cli_plan_diff_schema_error_and_bad_file_emit_error_json(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setattr("sys.stdin", io.StringIO('{"selections": "not-a-list"}'))
        exit_code = main(["plan-diff"])
        captured = capsys.readouterr()
        assert exit_code == 1
        assert captured.out == ""
        payload = ErrorPayload.model_validate_json(captured.err)
        assert payload.error_code == ErrorCode.SCHEMA_ERROR

        missing_code = main(["plan-diff", "--input", "/nonexistent/plan.json"])
        captured_missing = capsys.readouterr()
        assert missing_code == 1
        assert ErrorPayload.model_validate_json(captured_missing.err).error_code == ErrorCode.INVALID_INPUT

        bad_utf8 = tmp_path / "bad.json"
        bad_utf8.write_bytes(b"\xff\xfe{}")
        bad_code = main(["plan-diff", "--input", str(bad_utf8)])
        captured_bad = capsys.readouterr()
        assert bad_code == 1
        assert ErrorPayload.model_validate_json(captured_bad.err).error_code == ErrorCode.INVALID_INPUT


class TestTrackedSpicesAndAliases:
    """Verify PR #5 gram-tracked spice density subtraction, Pantry.Aliases, and false-positive guards."""

    def test_gram_tracked_spices_subtract_us_volume_recipes_and_emit_net_shortage(self) -> None:
        r1 = _make_recipe(
            "Greek Chicken",
            [
                # 2 tsp oregano = 2.0 g -> covered by 3 g pantry (leaves 1.0 g = 1 tsp)
                Ingredient(raw="2 tsp dried oregano", quantity=2.0, unit="tsp", name="dried oregano"),
                # 1 tsp kosher salt matched via Sea Salt alias "salt" = 6.0 g -> covered by 150 g
                Ingredient(raw="1 tsp kosher salt", quantity=1.0, unit="tsp", name="kosher salt"),
                # 1 tsp freshly ground black pepper = 2.3 g -> covered by 44 g
                Ingredient(
                    raw="1 tsp freshly ground black pepper",
                    quantity=1.0,
                    unit="tsp",
                    name="freshly ground black pepper",
                ),
                # 1 tsp pure vanilla extract -> volume-to-volume against 1 fl oz (6 tsp)
                Ingredient(raw="1 tsp pure vanilla extract", quantity=1.0, unit="tsp", name="pure vanilla extract"),
            ],
        )
        r2 = _make_recipe(
            "Herb Roasted Veg",
            [
                # Additional 2 tsp oregano -> 4 tsp total needed vs 3 g (3 tsp) on hand -> 1 tsp shortage
                Ingredient(raw="2 tsp oregano", quantity=2.0, unit="tsp", name="oregano"),
            ],
        )
        pantry = [
            PantryItem(item="Oregano", aisle=Aisle.SPICES_OILS, quantity=3.0, unit="g", aliases=["dried oregano"]),
            PantryItem(item="Sea Salt", aisle=Aisle.SPICES_OILS, quantity=150.0, unit="g", aliases=["salt"]),
            PantryItem(
                item="Black Pepper",
                aisle=Aisle.SPICES_OILS,
                quantity=44.0,
                unit="g",
                aliases=["ground black pepper"],
            ),
            PantryItem(item="Vanilla Extract", aisle=Aisle.SPICES_OILS, quantity=1.0, unit="fl oz"),
        ]

        output = compute_plan_diff(
            PlanDiffInput(
                selections=[PlanSelection(recipe=r1), PlanSelection(recipe=r2)],
                pantry_in_stock=pantry,
            )
        )
        assert output.warnings == []

        # Exact match "oregano" (2 tsp = 2 g) runs first, leaving 1 g (1 tsp) for "dried oregano" (2 tsp) -> 1 tsp net
        assert len(output.items) == 1
        assert output.items[0].name == "dried oregano"
        assert output.items[0].quantity == pytest.approx(1.0)
        assert output.items[0].unit == "tsp"
        assert output.items[0].display == "Dried oregano — 1 tsp"

        excluded = {(ex.name, ex.matched_pantry_item) for ex in output.excluded_pantry}
        assert excluded == {
            ("oregano", "Oregano"),
            ("kosher salt", "Sea Salt"),
            ("freshly ground black pepper", "Black Pepper"),
            ("pure vanilla extract", "Vanilla Extract"),
        }

    def test_reverse_cross_dimension_spice_and_unmapped_item_still_warns(self) -> None:
        recipe = _make_recipe(
            "Spice Check",
            [
                # Recipe in g, pantry in tsp (mapped spice: cumin 2.1 g/tsp -> 2 tsp = 4.2 g covers 4 g)
                Ingredient(raw="4 g cumin", quantity=4.0, unit="g", name="cumin"),
                # Unmapped item (cinnamon sticks): never guess g <-> tsp
                Ingredient(raw="1 tsp cinnamon sticks", quantity=1.0, unit="tsp", name="cinnamon sticks"),
            ],
        )
        pantry = [
            PantryItem(item="Cumin", aisle=Aisle.SPICES_OILS, quantity=2.0, unit="tsp"),
            PantryItem(item="Cinnamon Sticks", aisle=Aisle.SPICES_OILS, quantity=130.0, unit="g"),
        ]

        output = compute_plan_diff(PlanDiffInput(selections=[PlanSelection(recipe=recipe)], pantry_in_stock=pantry))
        assert [(ex.name, ex.matched_pantry_item) for ex in output.excluded_pantry] == [("cumin", "Cumin")]
        assert len(output.items) == 1
        assert output.items[0].name == "cinnamon stick"
        assert output.items[0].quantity == pytest.approx(1.0)
        assert output.items[0].unit == "tsp"
        assert len(output.warnings) == 1
        assert "Cinnamon Sticks" in output.warnings[0]

    def test_aliases_matching_primary_precedence_and_nuts_pasta_guards(self) -> None:
        recipe = _make_recipe(
            "Pantry Aliases & Guards",
            [
                Ingredient(raw="2 tbsp low-sodium soy sauce", quantity=2.0, unit="tbsp", name="low-sodium soy sauce"),
                Ingredient(raw="1 tsp italian seasoning", quantity=1.0, unit="tsp", name="italian seasoning"),
                Ingredient(raw="1 tsp n'orleans cajun", quantity=1.0, unit="tsp", name="n'orleans cajun"),
                # Must NOT match Mixed Nuts / Nuts or Pasta
                Ingredient(raw="1/2 cup walnuts", quantity=0.5, unit="cup", name="walnuts"),
                Ingredient(raw="1/2 cup pecans", quantity=0.5, unit="cup", name="pecans"),
                Ingredient(raw="8 oz egg noodles", quantity=8.0, unit="oz", name="egg noodles"),
            ],
        )
        pantry = [
            PantryItem(
                item="Tamari",
                aisle=Aisle.SPICES_OILS,
                quantity=7.0,
                unit="fl oz",
                aliases=["soy sauce", "gluten-free soy sauce"],
            ),
            PantryItem(
                item="Italian Herb Seasoning",
                aisle=Aisle.SPICES_OILS,
                quantity=5.0,
                unit="g",
                aliases=["italian herb", "italian seasoning"],
            ),
            PantryItem(
                item="N'Orleans Cajun Seasoning",
                aisle=Aisle.SPICES_OILS,
                quantity=30.0,
                unit="g",
                aliases=["n\u2019orleans cajun"],
            ),
            PantryItem(item="Mixed Nuts", aisle=Aisle.GRAINS_DRY_GOODS, quantity=500.0, unit="g"),
            PantryItem(item="Pasta", aisle=Aisle.GRAINS_DRY_GOODS, quantity=2.0, unit="lb"),
        ]

        output = compute_plan_diff(PlanDiffInput(selections=[PlanSelection(recipe=recipe)], pantry_in_stock=pantry))
        assert output.warnings == []
        assert {(ex.name, ex.matched_pantry_item) for ex in output.excluded_pantry} == {
            ("low-sodium soy sauce", "Tamari"),
            ("italian seasoning", "Italian Herb Seasoning"),
            ("n'orleans cajun", "N'Orleans Cajun Seasoning"),
        }
        assert {item.name for item in output.items} == {"walnut", "pecan", "egg noodle"}

    def test_alias_collision_preserves_primary_item_and_emits_warning(self) -> None:
        recipe = _make_recipe(
            "Salt Collision",
            [Ingredient(raw="1 tsp salt", quantity=1.0, unit="tsp", name="salt")],
        )
        pantry = [
            PantryItem(item="Sea Salt", aisle=Aisle.SPICES_OILS, quantity=150.0, unit="g", aliases=["salt"]),
            PantryItem(item="Salt", aisle=Aisle.SPICES_OILS, quantity=50.0, unit="g"),
        ]
        output = compute_plan_diff(PlanDiffInput(selections=[PlanSelection(recipe=recipe)], pantry_in_stock=pantry))
        assert [(ex.name, ex.matched_pantry_item) for ex in output.excluded_pantry] == [("salt", "Salt")]
        assert len(output.warnings) == 1
        assert "collides" in output.warnings[0]
