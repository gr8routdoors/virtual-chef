"""Unit tests for unit_normalizer (Section 5.3 aliases, conversions, merging, singularization)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from virtual_chef.unit_normalizer import (
    VOLUME_TO_ML,
    WEIGHT_TO_G,
    MeasuredQuantity,
    UnitDimension,
    UnitSystem,
    format_quantity,
    get_unit_dimension,
    get_unit_system,
    lookup_spice_density_g_per_tsp,
    merge_compatible_quantities,
    normalize_ingredient_name,
    normalize_unit,
    to_base_amount,
    units_are_compatible,
)


class TestUnitAliasesAndMetadata:
    """Verify Section 5.3 canonical tokens, aliases, dimensions, and exact base factors."""

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("tsp", "tsp"),
            ("teaspoon", "tsp"),
            ("teaspoons", "tsp"),
            ("t.", "tsp"),
            ("tbsp", "tbsp"),
            ("tablespoon", "tbsp"),
            ("tablespoons", "tbsp"),
            ("T.", "tbsp"),
            ("fl oz", "fl_oz"),
            ("fluid ounce", "fl_oz"),
            ("fluid ounces", "fl_oz"),
            ("fl. oz.", "fl_oz"),
            ("cup", "cup"),
            ("cups", "cup"),
            ("c.", "cup"),
            ("ml", "ml"),
            ("milliliters", "ml"),
            ("l", "l"),
            ("liters", "l"),
            ("oz", "oz"),
            ("ounces", "oz"),
            ("lb", "lb"),
            ("lbs", "lb"),
            ("pounds", "lb"),
            ("g", "g"),
            ("grams", "g"),
            ("kg", "kg"),
            ("kilograms", "kg"),
            ("cloves", "clove"),
            ("pieces", "piece"),
            ("whole", "whole"),
            ("cans", "can"),
            ("bunches", "bunch"),
            ("stalks", "stalk"),
            ("sprigs", "sprig"),
            ("pinches", "pinch"),
            (None, None),
            ("   ", None),
            ("jar", "jar"),
        ],
    )
    def test_normalize_unit(self, raw: str | None, expected: str | None) -> None:
        assert normalize_unit(raw) == expected

    def test_exact_section_5_3_factors(self) -> None:
        assert VOLUME_TO_ML == {
            "tsp": 4.92892,
            "tbsp": 14.7868,
            "fl_oz": 29.5735,
            "cup": 236.588,
            "ml": 1.0,
            "l": 1000.0,
        }
        assert WEIGHT_TO_G == {
            "oz": 28.3495,
            "lb": 453.592,
            "g": 1.0,
            "kg": 1000.0,
        }
        assert to_base_amount(2.0, "tbsp") == (pytest.approx(29.5736), UnitDimension.VOLUME)
        assert to_base_amount(2.0, "lb") == (pytest.approx(907.184), UnitDimension.WEIGHT)
        assert to_base_amount(3.0, "clove") == (pytest.approx(3.0), UnitDimension.COUNT)

    def test_dimensions_systems_and_compatibility(self) -> None:
        assert get_unit_dimension("cup") == UnitDimension.VOLUME
        assert get_unit_dimension("ml") == UnitDimension.VOLUME
        assert get_unit_dimension("oz") == UnitDimension.WEIGHT
        assert get_unit_dimension("g") == UnitDimension.WEIGHT
        assert get_unit_dimension("bunch") == UnitDimension.COUNT
        assert get_unit_dimension(None) == UnitDimension.COUNT

        assert get_unit_system("tbsp") == UnitSystem.US
        assert get_unit_system("ml") == UnitSystem.METRIC
        assert get_unit_system("lb") == UnitSystem.US
        assert get_unit_system("kg") == UnitSystem.METRIC
        assert get_unit_system("can") == UnitSystem.COUNT

        assert units_are_compatible("tsp", "cup") is True
        assert units_are_compatible("tbsp", "ml") is True
        assert units_are_compatible("oz", "kg") is True
        assert units_are_compatible("clove", "cloves") is True
        assert units_are_compatible(None, None) is True

        assert units_are_compatible("cup", "oz") is False
        assert units_are_compatible("bunch", "tbsp") is False
        assert units_are_compatible("bunch", "sprig") is False
        assert units_are_compatible("can", None) is False


class TestMergingAndFormatting:
    """Verify US/metric promotion thresholds, cross-system merges, and display rounding."""

    def test_us_volume_promotions(self) -> None:
        # 1 tsp + 2 tsp = 3 tsp -> 1 tbsp
        tbsp_result = merge_compatible_quantities([MeasuredQuantity(1.0, "tsp"), MeasuredQuantity(2.0, "tsp")])
        assert tbsp_result == MeasuredQuantity(1.0, "tbsp")

        # 12 tbsp + 4 tbsp = 16 tbsp -> 1 cup
        cup_result = merge_compatible_quantities([MeasuredQuantity(12.0, "tbsp"), MeasuredQuantity(4.0, "tbsp")])
        assert cup_result == MeasuredQuantity(1.0, "cup")

        # 1 tbsp + 3 tsp = 2 tbsp
        mixed_tbsp = merge_compatible_quantities([MeasuredQuantity(1.0, "tbsp"), MeasuredQuantity(3.0, "tsp")])
        assert mixed_tbsp == MeasuredQuantity(2.0, "tbsp")

        # Under 3 tsp stays tsp
        small_tsp = merge_compatible_quantities([MeasuredQuantity(1.0, "tsp"), MeasuredQuantity(1.5, "tsp")])
        assert small_tsp == MeasuredQuantity(2.5, "tsp")

        # All-cup input under 1 cup preserves cup rather than downgrading to tbsp
        half_cup = merge_compatible_quantities([MeasuredQuantity(0.25, "cup"), MeasuredQuantity(0.25, "cup")])
        assert half_cup == MeasuredQuantity(0.5, "cup")

        # 8 fl_oz promotes to 1 cup; smaller all-fl_oz stays fl_oz
        assert merge_compatible_quantities([MeasuredQuantity(4.0, "fl_oz"), MeasuredQuantity(4.0, "fl_oz")]) == (
            MeasuredQuantity(1.0, "cup")
        )
        assert merge_compatible_quantities([MeasuredQuantity(2.0, "fl_oz"), MeasuredQuantity(2.0, "fl_oz")]) == (
            MeasuredQuantity(4.0, "fl_oz")
        )

    def test_us_weight_promotions(self) -> None:
        # 16 oz -> 1 lb
        assert merge_compatible_quantities([MeasuredQuantity(8.0, "oz"), MeasuredQuantity(8.0, "oz")]) == (
            MeasuredQuantity(1.0, "lb")
        )
        # 1.5 lb + 12 oz = 36 oz -> 2.25 lb
        assert merge_compatible_quantities([MeasuredQuantity(1.5, "lb"), MeasuredQuantity(12.0, "oz")]) == (
            MeasuredQuantity(2.25, "lb")
        )
        # Under 16 oz with mixed oz/lb uses oz
        assert merge_compatible_quantities([MeasuredQuantity(0.5, "lb"), MeasuredQuantity(4.0, "oz")]) == (
            MeasuredQuantity(12.0, "oz")
        )
        # All-lb input under 1 lb preserves lb
        assert merge_compatible_quantities([MeasuredQuantity(0.25, "lb"), MeasuredQuantity(0.25, "lb")]) == (
            MeasuredQuantity(0.5, "lb")
        )

    def test_all_metric_kept_metric(self) -> None:
        assert merge_compatible_quantities([MeasuredQuantity(250.0, "ml"), MeasuredQuantity(500.0, "ml")]) == (
            MeasuredQuantity(750.0, "ml")
        )
        assert merge_compatible_quantities([MeasuredQuantity(600.0, "ml"), MeasuredQuantity(400.0, "ml")]) == (
            MeasuredQuantity(1.0, "l")
        )
        assert merge_compatible_quantities([MeasuredQuantity(400.0, "g"), MeasuredQuantity(350.0, "g")]) == (
            MeasuredQuantity(750.0, "g")
        )
        assert merge_compatible_quantities([MeasuredQuantity(600.0, "g"), MeasuredQuantity(650.0, "g")]) == (
            MeasuredQuantity(1.25, "kg")
        )

    def test_cross_system_us_plus_metric_uses_us_display(self) -> None:
        # 8 oz (226.796 g) + 250 g = 476.796 g = 1.05116 lb -> 1.05 lb
        weight_merged = merge_compatible_quantities([MeasuredQuantity(8.0, "oz"), MeasuredQuantity(250.0, "g")])
        assert weight_merged == MeasuredQuantity(1.05, "lb")

        # 1 cup (236.588 ml) + 250 ml = 486.588 ml = 2.0567 cup -> 2.06 cup
        vol_merged = merge_compatible_quantities([MeasuredQuantity(1.0, "cup"), MeasuredQuantity(250.0, "ml")])
        assert vol_merged == MeasuredQuantity(2.06, "cup")

        # 2 tbsp (29.5736 ml) + 30 ml = 59.5736 ml = 4.0288 tbsp -> 4.03 tbsp
        small_vol = merge_compatible_quantities([MeasuredQuantity(2.0, "tbsp"), MeasuredQuantity(30.0, "ml")])
        assert small_vol == MeasuredQuantity(4.03, "tbsp")

    def test_count_merge_and_errors(self) -> None:
        assert merge_compatible_quantities([MeasuredQuantity(2.0, "clove"), MeasuredQuantity(3.0, "cloves")]) == (
            MeasuredQuantity(5.0, "clove")
        )
        assert merge_compatible_quantities([MeasuredQuantity(1.0, None), MeasuredQuantity(2.0, None)]) == (
            MeasuredQuantity(3.0, None)
        )

        with pytest.raises(ValueError, match="empty"):
            merge_compatible_quantities([])

        with pytest.raises(ValueError, match="Incompatible units"):
            merge_compatible_quantities([MeasuredQuantity(1.0, "bunch"), MeasuredQuantity(2.0, "tbsp")])

    @pytest.mark.parametrize(
        ("qty", "expected"),
        [
            (2.0, "2"),
            (2.0001, "2"),
            (2.5, "2.5"),
            (2.25, "2.25"),
            (1 / 3, "0.33"),
            (2 / 3, "0.67"),
            (0.001, "0.001"),
            (0.00001, "1e-05"),
        ],
    )
    def test_format_quantity(self, qty: float, expected: str) -> None:
        assert format_quantity(qty) == expected


class TestSingularization:
    """Verify deterministic singular/plural ingredient name normalization."""

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("Lemons", "lemon"),
            ("cherry tomatoes", "cherry tomato"),
            ("sweet potatoes", "sweet potato"),
            ("strawberries", "strawberry"),
            ("bay leaves", "bay leaf"),
            ("radishes", "radish"),
            ("peaches", "peach"),
            ("garlic cloves", "garlic clove"),
            ("boneless skinless chicken thighs", "boneless skinless chicken thigh"),
            ("hummus", "hummus"),
            ("couscous", "couscous"),
            ("asparagus", "asparagus"),
            ("lemongrass", "lemongrass"),
            ("molasses", "molasses"),
            ("rolled oats", "rolled oats"),
            ("mixed greens", "mixed greens"),
            ("  Extra Virgin   Olive Oil  ", "extra virgin olive oil"),
            ("N\u2019Orleans Cajun Seasoning", "n'orleans cajun seasoning"),
        ],
    )
    def test_normalize_ingredient_name(self, raw: str, expected: str) -> None:
        assert normalize_ingredient_name(raw) == expected


class TestSpiceDensityLookup:
    """Verify curated USDA/label spice density lookup and strict None fallback for unmapped items."""

    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("Adobo Seasoning", Decimal("4.0")),
            ("Black Pepper", Decimal("2.3")),
            ("Cajun Seasoning", Decimal("3.2")),
            ("Cayenne Pepper", Decimal("1.8")),
            ("Chili Powder", Decimal("2.7")),
            ("Cinnamon", Decimal("2.6")),
            ("Cloves", Decimal("2.1")),
            ("Coconut Oil", Decimal("4.53")),
            ("Cumin", Decimal("2.1")),
            ("Curry Powder", Decimal("2.0")),
            ("Garlic Powder", Decimal("3.1")),
            ("Ginger Powder", Decimal("1.8")),
            ("Honey", Decimal("7.0")),
            ("Italian Herb Seasoning", Decimal("1.0")),
            ("Jamaican Jerk Seasoning", Decimal("3.0")),
            ("Kick'n Chicken Seasoning", Decimal("3.2")),
            ("Lemon Pepper", Decimal("3.6")),
            ("Montreal Steak Seasoning", Decimal("3.2")),
            ("N'Orleans Cajun Seasoning", Decimal("3.2")),
            ("N\u2019Orleans Cajun", Decimal("3.2")),
            ("Nutmeg", Decimal("2.2")),
            ("Onion Powder", Decimal("2.4")),
            ("Orange Saz\u00f3n", Decimal("4.0")),
            ("Oregano", Decimal("1.0")),
            ("Paprika", Decimal("2.3")),
            ("Sage", Decimal("0.7")),
            ("Saz\u00f3n", Decimal("4.0")),
            ("Sea Salt", Decimal("6.0")),
            ("Kosher Salt", Decimal("4.8")),
            ("Seafood Magic", Decimal("3.2")),
            ("Turmeric", Decimal("3.0")),
            ("White Pepper", Decimal("2.4")),
            ("Whole Cloves", Decimal("2.0")),
            ("Baking Powder", Decimal("4.6")),
            ("Baking Soda", Decimal("4.6")),
            ("Cocoa Powder", Decimal("1.8")),
            ("freshly ground black pepper", Decimal("2.3")),
            ("dried oregano", Decimal("1.0")),
        ],
    )
    def test_seeded_spices_and_variants_resolve_deterministically(self, name: str, expected: Decimal) -> None:
        assert lookup_spice_density_g_per_tsp(name) == expected

    def test_priority_order_prefers_pantry_item_over_recipe_modifier(self) -> None:
        # Pantry item "Sea Salt" (6.0 g/tsp) takes priority over recipe "kosher salt" (4.8 g/tsp)
        assert lookup_spice_density_g_per_tsp("Sea Salt", "salt", "kosher salt") == Decimal("6.0")

    @pytest.mark.parametrize(
        "unmapped",
        [
            "quinoa",
            "flour",
            "Cinnamon Sticks",
            "garlic clove",
            "Mixed Nuts",
            "Pasta",
            "egg noodles",
            "olive oil",
            "chicken broth",
            "mystery spice blend",
        ],
    )
    def test_unmapped_items_return_none(self, unmapped: str) -> None:
        assert lookup_spice_density_g_per_tsp(unmapped) is None
