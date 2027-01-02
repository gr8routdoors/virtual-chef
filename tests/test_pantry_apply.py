"""Unit and CLI tests for `pantry_apply` and `virtual-chef pantry-apply`."""

from __future__ import annotations

import io
import json
from decimal import Decimal
from pathlib import Path

import pytest

from virtual_chef.cli import main
from virtual_chef.models import (
    ErrorCode,
    ErrorPayload,
    Ingredient,
    PantryApplyInput,
    PantryApplyOutput,
    PantryDelta,
    PantryRow,
    Recipe,
    VirtualChefError,
)
from virtual_chef.pantry_apply import (
    apply_pantry_update,
    convert_decimal_unit,
    normalize_pantry_apply_unit,
)


def _make_recipe(
    title: str,
    ingredients: list[Ingredient],
    *,
    servings: int | float | None = 4,
) -> Recipe:
    return Recipe(
        title=title,
        source_url="https://example.com/recipe",
        servings=servings,
        ingredients=ingredients,
    )


class TestDecimalUnitMath:
    """Verify exact Decimal conversions and unit alias normalization for pantry-apply."""

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("tsp", "tsp"),
            ("teaspoons", "tsp"),
            ("t.", "tsp"),
            ("tbsp", "tbsp"),
            ("tablespoons", "tbsp"),
            ("T.", "tbsp"),
            ("fl oz", "fl oz"),
            ("fl_oz", "fl oz"),
            ("fluid ounces", "fl oz"),
            ("c", "cup"),
            ("c.", "cup"),
            ("cups", "cup"),
            ("g", "g"),
            ("grams", "g"),
            ("oz", "oz"),
            ("ounces", "oz"),
            ("lb", "lb"),
            ("lbs", "lb"),
            ("pounds", "lb"),
            ("count", "count"),
            ("counts", "count"),
            ("can", "can"),
            ("cans", "can"),
            ("handful", None),
            ("bunch", None),
            ("furlong", None),
            ("", None),
            (None, None),
        ],
    )
    def test_normalize_pantry_apply_unit(self, raw: str | None, expected: str | None) -> None:
        assert normalize_pantry_apply_unit(raw) == expected

    def test_exact_same_dimension_conversions_and_mismatch_none(self) -> None:
        assert convert_decimal_unit(Decimal(1), "lb", "oz") == Decimal(16)
        assert convert_decimal_unit(Decimal(1), "cup", "tbsp") == Decimal(16)
        assert convert_decimal_unit(Decimal(1), "cup", "fl oz") == Decimal(8)
        assert convert_decimal_unit(Decimal(1), "tbsp", "tsp") == Decimal(3)
        assert convert_decimal_unit(Decimal(2), "can", "can") == Decimal(2)
        assert convert_decimal_unit(Decimal(3), "count", "count") == Decimal(3)

        # Never invent density or cross-discrete conversions
        assert convert_decimal_unit(Decimal(1), "cup", "oz") is None
        assert convert_decimal_unit(Decimal(1), "oz", "cup") is None
        assert convert_decimal_unit(Decimal(1), "can", "count") is None


class TestRestockMode:
    """Verify restock unit preservation, binary staples, warnings, mismatches, and new candidates."""

    def test_restock_preserves_existing_row_unit_16oz_plus_1lb_equals_32oz(self) -> None:
        pantry = [
            PantryRow(
                id="p-quinoa",
                item="quinoa",
                aisle="Grains & Dry Goods",
                track_qty=True,
                quantity=16.0,
                unit="oz",
                in_stock=True,
            ),
            PantryRow(
                id="p-broth",
                item="chicken broth",
                aisle="Canned & Jarred",
                track_qty=True,
                quantity=8.0,
                unit="fl oz",
                in_stock=True,
            ),
            PantryRow(
                id="p-beans",
                item="black beans",
                aisle="Canned & Jarred",
                track_qty=True,
                quantity=2.0,
                unit="can",
                in_stock=True,
            ),
        ]
        deltas = [
            PantryDelta(item="quinoa", quantity=1.0, unit="lbs", aisle="Grains & Dry Goods"),
            PantryDelta(item="low-sodium chicken broth", quantity=1.0, unit="cups", aisle="Canned & Jarred"),
            PantryDelta(item="black beans", quantity=3.0, unit="cans", aisle="Canned & Jarred"),
        ]

        out = apply_pantry_update(
            PantryApplyInput(mode="restock", event_key="restock-001", pantry=pantry, deltas=deltas)
        )
        assert out.warnings == []
        assert out.new_candidates == []
        assert out.skipped == []

        by_id = {row.id: row for row in out.applied}
        assert by_id["p-quinoa"].prev_quantity == pytest.approx(16.0)
        assert by_id["p-quinoa"].new_quantity == pytest.approx(32.0)
        assert by_id["p-quinoa"].unit == "oz"
        assert by_id["p-quinoa"].depleted is False

        assert by_id["p-broth"].new_quantity == pytest.approx(16.0)
        assert by_id["p-broth"].unit == "fl oz"

        assert by_id["p-beans"].new_quantity == pytest.approx(5.0)
        assert by_id["p-beans"].unit == "can"

    def test_restock_binary_staple_stays_binary_and_sets_in_stock_true(self) -> None:
        pantry = [
            PantryRow(
                id="p-salt",
                item="salt",
                aisle="Spices & Oils",
                track_qty=False,
                quantity=None,
                unit=None,
                in_stock=False,
            )
        ]
        deltas = [PantryDelta(item="kosher salt", quantity=16.0, unit="oz", aisle="Spices & Oils")]

        out = apply_pantry_update(
            PantryApplyInput(mode="restock", event_key="restock-bin", pantry=pantry, deltas=deltas)
        )
        assert out.warnings == []
        assert out.new_candidates == []
        assert [(s.id, s.item, s.reason) for s in out.skipped] == [("p-salt", "salt", "binary_staple")]
        assert len(out.applied) == 1
        row = out.applied[0]
        assert row.prev_quantity is None
        assert row.new_quantity is None
        assert row.unit is None
        assert row.prev_in_stock is False
        assert row.new_in_stock is True
        assert row.depleted is False

    def test_restock_missing_or_non_positive_qty_warns_and_sets_in_stock_true(self) -> None:
        pantry = [
            PantryRow(
                id="p-oats",
                item="rolled oats",
                aisle="Grains & Dry Goods",
                track_qty=True,
                quantity=4.0,
                unit="cup",
                in_stock=False,
            ),
            PantryRow(
                id="p-rice",
                item="brown rice",
                aisle="Grains & Dry Goods",
                track_qty=True,
                quantity=2.0,
                unit="lb",
                in_stock=False,
            ),
        ]
        deltas = [
            PantryDelta(item="rolled oats", quantity=None, unit="cup", aisle="Grains & Dry Goods"),
            PantryDelta(item="brown rice", quantity=0.0, unit="lb", aisle="Grains & Dry Goods"),
        ]

        out = apply_pantry_update(
            PantryApplyInput(mode="restock", event_key="restock-warn", pantry=pantry, deltas=deltas)
        )
        assert len(out.warnings) == 2
        by_id = {row.id: row for row in out.applied}
        assert by_id["p-oats"].new_quantity == pytest.approx(4.0)
        assert by_id["p-oats"].new_in_stock is True
        assert by_id["p-rice"].new_quantity == pytest.approx(2.0)
        assert by_id["p-rice"].new_in_stock is True

    def test_restock_initializes_null_quantity_from_delta(self) -> None:
        pantry = [
            PantryRow(
                id="p-lentils",
                item="brown lentils",
                aisle="Grains & Dry Goods",
                track_qty=True,
                quantity=None,
                unit=None,
                in_stock=False,
            ),
            PantryRow(
                id="p-oats",
                item="rolled oats",
                aisle="Grains & Dry Goods",
                track_qty=True,
                quantity=None,
                unit="oz",
                in_stock=False,
            ),
        ]
        deltas = [
            PantryDelta(item="brown lentils", quantity=2.0, unit="lbs", aisle="Grains & Dry Goods"),
            PantryDelta(item="rolled oats", quantity=1.0, unit="lb", aisle="Grains & Dry Goods"),
        ]

        out = apply_pantry_update(
            PantryApplyInput(mode="restock", event_key="restock-init", pantry=pantry, deltas=deltas)
        )
        assert out.warnings == []
        by_id = {row.id: row for row in out.applied}
        assert by_id["p-lentils"].prev_quantity is None
        assert by_id["p-lentils"].new_quantity == pytest.approx(2.0)
        assert by_id["p-lentils"].unit == "lb"
        assert by_id["p-lentils"].new_in_stock is True

        assert by_id["p-oats"].prev_quantity is None
        assert by_id["p-oats"].new_quantity == pytest.approx(16.0)
        assert by_id["p-oats"].unit == "oz"

    def test_restock_dimension_mismatch_invalid_units_and_new_candidates(self) -> None:
        pantry = [
            PantryRow(
                id="p-quinoa",
                item="quinoa",
                aisle="Grains & Dry Goods",
                track_qty=True,
                quantity=2.0,
                unit="cup",
                in_stock=True,
            ),
            PantryRow(
                id="p-oil",
                item="olive oil",
                aisle="Spices & Oils",
                track_qty=True,
                quantity=1.0,
                unit="cup",
                in_stock=True,
            ),
        ]
        deltas = [
            # Dimension mismatch: oz weight vs cup volume
            PantryDelta(item="quinoa", quantity=16.0, unit="oz", aisle="Grains & Dry Goods"),
            # Invalid unit
            PantryDelta(item="olive oil", quantity=2.0, unit="glugs", aisle="Spices & Oils"),
            # Unmatched item -> new_candidates[]
            PantryDelta(item="tahini", quantity=16.0, unit="ounces", aisle="Canned & Jarred"),
        ]

        out = apply_pantry_update(
            PantryApplyInput(mode="restock", event_key="restock-mismatch", pantry=pantry, deltas=deltas)
        )
        assert out.applied == []
        assert len(out.warnings) == 2
        assert any("quinoa" in w and "incompatible" in w for w in out.warnings)
        assert any("glugs" in w and "olive oil" in w for w in out.warnings)
        assert len(out.new_candidates) == 1
        assert out.new_candidates[0].item == "tahini"
        assert out.new_candidates[0].quantity == pytest.approx(16.0)
        assert out.new_candidates[0].unit == "oz"
        assert out.new_candidates[0].aisle == "Canned & Jarred"

    def test_restock_accumulates_duplicate_deltas_into_single_row_update(self) -> None:
        pantry = [
            PantryRow(
                id="p-quinoa",
                item="quinoa",
                aisle="Grains & Dry Goods",
                track_qty=True,
                quantity=8.0,
                unit="oz",
                in_stock=True,
            )
        ]
        deltas = [
            PantryDelta(item="quinoa", quantity=8.0, unit="oz", aisle="Grains & Dry Goods"),
            PantryDelta(item="organic quinoa", quantity=1.0, unit="lb", aisle="Grains & Dry Goods"),
        ]

        out = apply_pantry_update(
            PantryApplyInput(mode="restock", event_key="restock-dup", pantry=pantry, deltas=deltas)
        )
        assert out.warnings == []
        assert len(out.applied) == 1
        assert out.applied[0].prev_quantity == pytest.approx(8.0)
        assert out.applied[0].new_quantity == pytest.approx(32.0)
        assert out.applied[0].unit == "oz"

    def test_restock_unmatched_non_positive_qty_warns_and_clears_candidate_quantity(self) -> None:
        out = apply_pantry_update(
            PantryApplyInput(
                mode="restock",
                event_key="restock-neg-cand",
                pantry=[],
                deltas=[
                    PantryDelta(item="tahini", quantity=-2.0, unit="oz", aisle="Canned & Jarred"),
                    PantryDelta(item="farro", quantity=0.0, unit="cup", aisle="Grains & Dry Goods"),
                ],
            )
        )
        assert out.applied == []
        assert len(out.warnings) == 2
        assert any("tahini" in w and "Non-positive" in w for w in out.warnings)
        assert any("farro" in w and "Non-positive" in w for w in out.warnings)
        assert [(c.item, c.quantity, c.unit) for c in out.new_candidates] == [
            ("tahini", None, "oz"),
            ("farro", None, "cup"),
        ]

    def test_duplicate_normalized_pantry_item_names_emit_warning_and_keep_first_row(self) -> None:
        pantry = [
            PantryRow(
                id="p1",
                item="quinoa",
                aisle="Grains & Dry Goods",
                track_qty=True,
                quantity=1.0,
                unit="cup",
                in_stock=True,
            ),
            PantryRow(
                id="p2",
                item="Quinoa",
                aisle="Grains & Dry Goods",
                track_qty=True,
                quantity=5.0,
                unit="cup",
                in_stock=True,
            ),
        ]
        out = apply_pantry_update(
            PantryApplyInput(
                mode="restock",
                event_key="restock-dup-name",
                pantry=pantry,
                deltas=[PantryDelta(item="quinoa", quantity=2.0, unit="cup", aisle="Grains & Dry Goods")],
            )
        )
        assert len(out.warnings) == 1
        assert "p2" in out.warnings[0] and "p1" in out.warnings[0]
        assert len(out.applied) == 1
        assert out.applied[0].id == "p1"
        assert out.applied[0].new_quantity == pytest.approx(3.0)


class TestConsumeMode:
    """Verify consume scaling, epsilon clamp, duplicate lines, binary skip, mismatches, and hard fails."""

    def test_consume_scaling_subtraction_and_binary_skip(self) -> None:
        pantry = [
            PantryRow(
                id="p-broth",
                item="chicken broth",
                aisle="Canned & Jarred",
                track_qty=True,
                quantity=4.0,
                unit="cup",
                in_stock=True,
            ),
            PantryRow(
                id="p-oil",
                item="olive oil",
                aisle="Spices & Oils",
                track_qty=True,
                quantity=1.0,
                unit="cup",
                in_stock=True,
            ),
            PantryRow(
                id="p-salt",
                item="salt",
                aisle="Spices & Oils",
                track_qty=False,
                quantity=None,
                unit=None,
                in_stock=True,
            ),
            PantryRow(
                id="p-oregano",
                item="oregano",
                aisle="Spices & Oils",
                track_qty=True,
                quantity=None,
                unit="tsp",
                in_stock=True,
            ),
        ]
        recipe = _make_recipe(
            "Lemon Soup",
            [
                # 1 cup * (6/4) = 1.5 cup -> 4.0 - 1.5 = 2.5 cup
                Ingredient(
                    raw="1 cup low-sodium chicken broth", quantity=1.0, unit="cup", name="low-sodium chicken broth"
                ),
                # 4 tbsp * (6/4) = 6 tbsp = 0.375 cup -> 1.0 - 0.375 = 0.625 cup
                Ingredient(
                    raw="4 tbsp extra virgin olive oil", quantity=4.0, unit="tbsp", name="extra virgin olive oil"
                ),
                Ingredient(raw="1 tsp kosher salt", quantity=1.0, unit="tsp", name="kosher salt"),
                Ingredient(raw="1 tsp dried oregano", quantity=1.0, unit="tsp", name="dried oregano"),
                # Perishable not in pantry -> silently ignored
                Ingredient(raw="2 lemons", quantity=2.0, unit=None, name="lemons"),
            ],
            servings=4,
        )

        out = apply_pantry_update(
            PantryApplyInput(
                mode="consume",
                event_key="cook-001",
                pantry=pantry,
                recipe=recipe,
                servings_cooked=6.0,
            )
        )
        assert out.warnings == []
        assert out.new_candidates == []
        assert {(s.id, s.reason) for s in out.skipped} == {
            ("p-salt", "binary_staple"),
            ("p-oregano", "binary_staple"),
        }

        by_id = {row.id: row for row in out.applied}
        assert set(by_id.keys()) == {"p-broth", "p-oil"}
        assert by_id["p-broth"].prev_quantity == pytest.approx(4.0)
        assert by_id["p-broth"].new_quantity == pytest.approx(2.5)
        assert by_id["p-broth"].unit == "cup"
        assert by_id["p-broth"].new_in_stock is True
        assert by_id["p-broth"].depleted is False

        assert by_id["p-oil"].new_quantity == pytest.approx(0.625)
        assert by_id["p-oil"].unit == "cup"
        assert by_id["p-oil"].depleted is False

    def test_consume_epsilon_clamp_and_duplicate_lines_deplete_cleanly(self) -> None:
        pantry = [
            PantryRow(
                id="p-quinoa",
                item="quinoa",
                aisle="Grains & Dry Goods",
                track_qty=True,
                quantity=1.0,
                unit="cup",
                in_stock=True,
            )
        ]
        # 1 cup - 3 * 0.3333 cup = 0.0001 cup <= 1e-3 -> clamps cleanly to 0.0, depleted=True
        recipe = _make_recipe(
            "Triple Quinoa",
            [
                Ingredient(raw="0.3333 cup quinoa", quantity=0.3333, unit="cup", name="quinoa"),
                Ingredient(raw="0.3333 cup quinoa", quantity=0.3333, unit="cup", name="quinoa"),
                Ingredient(raw="0.3333 cup quinoa", quantity=0.3333, unit="cup", name="quinoa"),
            ],
            servings=4,
        )

        out = apply_pantry_update(
            PantryApplyInput(
                mode="consume",
                event_key="cook-eps",
                pantry=pantry,
                recipe=recipe,
                servings_cooked=4.0,
            )
        )
        assert out.warnings == []
        assert len(out.applied) == 1
        row = out.applied[0]
        assert row.prev_quantity == pytest.approx(1.0)
        assert row.new_quantity == pytest.approx(0.0)
        assert row.unit == "cup"
        assert row.prev_in_stock is True
        assert row.new_in_stock is False
        assert row.depleted is True

    def test_consume_dimension_mismatch_and_invalid_unit_leave_row_unchanged(self) -> None:
        pantry = [
            PantryRow(
                id="p-quinoa",
                item="quinoa",
                aisle="Grains & Dry Goods",
                track_qty=True,
                quantity=16.0,
                unit="oz",
                in_stock=True,
            ),
            PantryRow(
                id="p-herbs",
                item="cilantro",
                aisle="Produce",
                track_qty=True,
                quantity=1.0,
                unit="cup",
                in_stock=True,
            ),
        ]
        recipe = _make_recipe(
            "Mismatch Bowl",
            [
                Ingredient(raw="1 cup quinoa", quantity=1.0, unit="cup", name="quinoa"),
                Ingredient(raw="1 bunch cilantro", quantity=1.0, unit="bunch", name="cilantro"),
            ],
            servings=2,
        )

        out = apply_pantry_update(
            PantryApplyInput(
                mode="consume",
                event_key="cook-mm",
                pantry=pantry,
                recipe=recipe,
                servings_cooked=2.0,
            )
        )
        assert out.applied == []
        assert len(out.warnings) == 2
        assert any("quinoa" in w and "incompatible" in w for w in out.warnings)
        assert any("bunch" in w and "cilantro" in w for w in out.warnings)

    def test_consume_hard_fails_on_invalid_servings_or_missing_recipe(self) -> None:
        valid_recipe = _make_recipe(
            "Valid",
            [Ingredient(raw="1 cup rice", quantity=1.0, unit="cup", name="rice")],
            servings=4,
        )
        null_servings_recipe = _make_recipe(
            "No Servings",
            [Ingredient(raw="1 cup rice", quantity=1.0, unit="cup", name="rice")],
            servings=None,
        )

        for bad_input in (
            PantryApplyInput(mode="consume", event_key="e1", pantry=[], recipe=None, servings_cooked=2),
            PantryApplyInput(mode="consume", event_key="e2", pantry=[], recipe=valid_recipe, servings_cooked=None),
            PantryApplyInput(mode="consume", event_key="e3", pantry=[], recipe=valid_recipe, servings_cooked=0),
            PantryApplyInput(mode="consume", event_key="e4", pantry=[], recipe=valid_recipe, servings_cooked=-2),
            PantryApplyInput(mode="consume", event_key="e5", pantry=[], recipe=null_servings_recipe, servings_cooked=2),
        ):
            with pytest.raises(VirtualChefError) as exc_info:
                apply_pantry_update(bad_input)
            assert exc_info.value.exit_code == 1
            assert exc_info.value.error_code == ErrorCode.INVALID_INPUT

    def test_duplicate_pantry_row_id_raises_domain_error_exit_2(self) -> None:
        pantry = [
            PantryRow(
                id="dup-1",
                item="quinoa",
                aisle="Grains & Dry Goods",
                track_qty=True,
                quantity=2.0,
                unit="cup",
                in_stock=True,
            ),
            PantryRow(
                id="dup-1",
                item="brown rice",
                aisle="Grains & Dry Goods",
                track_qty=True,
                quantity=2.0,
                unit="cup",
                in_stock=True,
            ),
        ]
        with pytest.raises(VirtualChefError) as exc_info:
            apply_pantry_update(PantryApplyInput(mode="restock", event_key="e-dup", pantry=pantry, deltas=[]))
        assert exc_info.value.exit_code == 2
        assert exc_info.value.error_code == ErrorCode.DOMAIN_ERROR


class TestNearMissFalsePositiveGuards:
    """Verify PR #3 hardened matcher prevents substring false positives in restock and consume."""

    def test_false_positive_guards_restock_and_consume(self) -> None:
        pantry = [
            PantryRow(
                id="p-salt",
                item="salt",
                aisle="Spices & Oils",
                track_qty=True,
                quantity=8.0,
                unit="oz",
                in_stock=True,
            ),
            PantryRow(
                id="p-corn",
                item="corn",
                aisle="Frozen",
                track_qty=True,
                quantity=4.0,
                unit="cup",
                in_stock=True,
            ),
            PantryRow(
                id="p-pepper",
                item="pepper",
                aisle="Spices & Oils",
                track_qty=True,
                quantity=4.0,
                unit="oz",
                in_stock=True,
            ),
            PantryRow(
                id="p-garlic",
                item="garlic",
                aisle="Produce",
                track_qty=True,
                quantity=6.0,
                unit="count",
                in_stock=True,
            ),
        ]
        deltas = [
            PantryDelta(item="unsalted butter", quantity=8.0, unit="oz", aisle="Dairy & Refrigerated"),
            PantryDelta(item="cornstarch", quantity=1.0, unit="cup", aisle="Grains & Dry Goods"),
            PantryDelta(item="bell pepper", quantity=2.0, unit="count", aisle="Produce"),
            PantryDelta(item="black pepper", quantity=2.0, unit="oz", aisle="Spices & Oils"),
            PantryDelta(item="garlic powder", quantity=2.0, unit="oz", aisle="Spices & Oils"),
        ]

        restock_out = apply_pantry_update(
            PantryApplyInput(mode="restock", event_key="guard-r", pantry=pantry, deltas=deltas)
        )
        assert restock_out.applied == []
        assert len(restock_out.new_candidates) == 5

        recipe = _make_recipe(
            "Guard Meal",
            [
                Ingredient(raw="2 tbsp unsalted butter", quantity=2.0, unit="tbsp", name="unsalted butter"),
                Ingredient(raw="1 tbsp cornstarch", quantity=1.0, unit="tbsp", name="cornstarch"),
                Ingredient(raw="1 bell pepper", quantity=1.0, unit=None, name="bell pepper"),
                Ingredient(raw="1 tsp black pepper", quantity=1.0, unit="tsp", name="black pepper"),
                Ingredient(raw="1 tsp garlic powder", quantity=1.0, unit="tsp", name="garlic powder"),
            ],
            servings=2,
        )
        consume_out = apply_pantry_update(
            PantryApplyInput(
                mode="consume",
                event_key="guard-c",
                pantry=pantry,
                recipe=recipe,
                servings_cooked=2.0,
            )
        )
        assert consume_out.applied == []
        assert consume_out.skipped == []
        assert consume_out.warnings == []


class TestCliPantryApply:
    """End-to-end offline CLI tests for `virtual-chef pantry-apply`."""

    def test_cli_pantry_apply_input_file_and_stdin_output_contract(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        payload = PantryApplyInput(
            mode="restock",
            event_key="evt-cli-1",
            pantry=[
                PantryRow(
                    id="p-1",
                    item="quinoa",
                    aisle="Grains & Dry Goods",
                    track_qty=True,
                    quantity=16.0,
                    unit="oz",
                    in_stock=True,
                )
            ],
            deltas=[PantryDelta(item="quinoa", quantity=1.0, unit="lb", aisle="Grains & Dry Goods")],
        )

        # Via --input file
        in_file = tmp_path / "apply.json"
        in_file.write_text(payload.model_dump_json(), encoding="utf-8")
        exit_file = main(["pantry-apply", "--input", str(in_file)])
        cap_file = capsys.readouterr()
        assert exit_file == 0
        assert cap_file.err == ""

        raw_dict = json.loads(cap_file.out)
        assert set(raw_dict.keys()) == {"event_key", "mode", "applied", "new_candidates", "skipped", "warnings"}
        assert "depleted" not in raw_dict
        parsed = PantryApplyOutput.model_validate(raw_dict)
        assert parsed.applied[0].new_quantity == pytest.approx(32.0)
        assert parsed.applied[0].unit == "oz"

        # Via stdin
        monkeypatch.setattr("sys.stdin", io.StringIO(payload.model_dump_json()))
        exit_stdin = main(["pantry-apply"])
        cap_stdin = capsys.readouterr()
        assert exit_stdin == 0
        assert PantryApplyOutput.model_validate_json(cap_stdin.out).applied[0].new_quantity == pytest.approx(32.0)

    def test_cli_pantry_apply_error_exit_codes_and_no_mode_flag(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        # No duplicate --mode CLI flag allowed
        code_mode_flag = main(["pantry-apply", "--mode", "restock"])
        cap_mode = capsys.readouterr()
        assert code_mode_flag == 1
        assert ErrorPayload.model_validate_json(cap_mode.err).error_code == ErrorCode.INVALID_INPUT

        # servings_cooked <= 0 -> exit 1
        bad_servings_cooked: dict[str, object] = {
            "mode": "consume",
            "event_key": "evt-bad-1",
            "pantry": [],
            "recipe": {"title": "Soup", "source_url": "https://example.com/s", "servings": 4, "ingredients": []},
            "servings_cooked": 0,
        }
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(bad_servings_cooked)))
        code_sc = main(["pantry-apply"])
        cap_sc = capsys.readouterr()
        assert code_sc == 1
        assert ErrorPayload.model_validate_json(cap_sc.err).error_code == ErrorCode.INVALID_INPUT

        # recipe.servings <= 0 -> exit 1 (Pydantic schema validation)
        bad_recipe_servings: dict[str, object] = {
            "mode": "consume",
            "event_key": "evt-bad-2",
            "pantry": [],
            "recipe": {"title": "Soup", "source_url": "https://example.com/s", "servings": 0, "ingredients": []},
            "servings_cooked": 2,
        }
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(bad_recipe_servings)))
        code_rs = main(["pantry-apply"])
        cap_rs = capsys.readouterr()
        assert code_rs == 1
        assert ErrorPayload.model_validate_json(cap_rs.err).error_code == ErrorCode.SCHEMA_ERROR

        # Duplicate pantry row IDs -> domain error exit 2
        dup_id_payload: dict[str, object] = {
            "mode": "restock",
            "event_key": "evt-dom",
            "pantry": [
                {
                    "id": "same-id",
                    "item": "quinoa",
                    "aisle": "Grains & Dry Goods",
                    "track_qty": True,
                    "quantity": 1.0,
                    "unit": "cup",
                    "in_stock": True,
                },
                {
                    "id": "same-id",
                    "item": "oats",
                    "aisle": "Grains & Dry Goods",
                    "track_qty": True,
                    "quantity": 1.0,
                    "unit": "cup",
                    "in_stock": True,
                },
            ],
            "deltas": [],
        }
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(dup_id_payload)))
        code_dom = main(["pantry-apply"])
        cap_dom = capsys.readouterr()
        assert code_dom == 2
        assert ErrorPayload.model_validate_json(cap_dom.err).error_code == ErrorCode.DOMAIN_ERROR


class TestTrackedSpicesAndAliasesApply:
    """Verify PR #5 tracked gram spices, volume<->weight conversion, aliases, and guards in pantry-apply."""

    def test_convert_decimal_unit_with_explicit_spice_density(self) -> None:
        # 1 tsp oregano (1.0 g/tsp) -> 1.0 g; 1 tbsp (3 tsp) -> 3.0 g
        assert convert_decimal_unit(Decimal(1), "tsp", "g", grams_per_tsp=Decimal("1.0")) == Decimal("1.0")
        assert convert_decimal_unit(Decimal(1), "tbsp", "g", grams_per_tsp=Decimal("1.0")) == Decimal("3.0")
        # Reverse: 6.3 g cumin (2.1 g/tsp) -> 3 tsp = 1 tbsp
        assert convert_decimal_unit(Decimal("6.3"), "g", "tsp", grams_per_tsp=Decimal("2.1")) == Decimal(3)
        assert convert_decimal_unit(Decimal("6.3"), "g", "tbsp", grams_per_tsp=Decimal("2.1")) == Decimal(1)
        # Still None without explicit density
        assert convert_decimal_unit(Decimal(1), "tsp", "g") is None

    def test_consume_gram_tracked_spices_small_amounts_and_depletion_clamp(self) -> None:
        pantry = [
            PantryRow(
                id="p-oregano",
                item="Oregano",
                aisle="Spices & Oils",
                track_qty=True,
                quantity=3.0,
                unit="g",
                in_stock=True,
                aliases=["dried oregano"],
            ),
            PantryRow(
                id="p-kickn",
                item="Kick'n Chicken Seasoning",
                aisle="Spices & Oils",
                track_qty=True,
                quantity=20.0,
                unit="g",
                in_stock=True,
                aliases=["kickn chicken"],
            ),
            PantryRow(
                id="p-cumin",
                item="Cumin",
                aisle="Spices & Oils",
                track_qty=True,
                quantity=25.0,
                unit="g",
                in_stock=True,
                aliases=["ground cumin"],
            ),
            PantryRow(
                id="p-salt",
                item="Sea Salt",
                aisle="Spices & Oils",
                track_qty=True,
                quantity=150.0,
                unit="g",
                in_stock=True,
                aliases=["salt"],
            ),
            PantryRow(
                id="p-pepper",
                item="Black Pepper",
                aisle="Spices & Oils",
                track_qty=True,
                quantity=44.0,
                unit="g",
                in_stock=True,
                aliases=["ground black pepper"],
            ),
            PantryRow(
                id="p-vanilla",
                item="Vanilla Extract",
                aisle="Spices & Oils",
                track_qty=True,
                quantity=1.0,
                unit="fl oz",
                in_stock=True,
            ),
            PantryRow(
                id="p-sticks",
                item="Cinnamon Sticks",
                aisle="Spices & Oils",
                track_qty=True,
                quantity=130.0,
                unit="g",
                in_stock=True,
            ),
        ]
        recipe = _make_recipe(
            "Spiced Roast",
            [
                # 1 tbsp = 3 tsp = 3.0 g -> 3.0 - 3.0 = 0.0 g (depleted=True)
                Ingredient(raw="1 tbsp dried oregano", quantity=1.0, unit="tbsp", name="dried oregano"),
                # 2 tsp * 3.2 g/tsp = 6.4 g -> 20.0 - 6.4 = 13.6 g
                Ingredient(raw="2 tsp kickn chicken", quantity=2.0, unit="tsp", name="kickn chicken"),
                # 1 tsp * 2.1 g/tsp = 2.1 g -> 25.0 - 2.1 = 22.9 g
                Ingredient(raw="1 tsp ground cumin", quantity=1.0, unit="tsp", name="ground cumin"),
                # 1 tsp kosher salt matched via Sea Salt alias "salt" -> 6.0 g -> 150.0 - 6.0 = 144.0 g
                Ingredient(raw="1 tsp kosher salt", quantity=1.0, unit="tsp", name="kosher salt"),
                # 1 tsp freshly ground black pepper -> 2.3 g -> 44.0 - 2.3 = 41.7 g
                Ingredient(
                    raw="1 tsp freshly ground black pepper",
                    quantity=1.0,
                    unit="tsp",
                    name="freshly ground black pepper",
                ),
                # 1.5 tsp pure vanilla extract = 0.25 fl oz -> 1.0 - 0.25 = 0.75 fl oz
                Ingredient(raw="1.5 tsp pure vanilla extract", quantity=1.5, unit="tsp", name="pure vanilla extract"),
                # Unmapped whole item: warns and leaves unchanged
                Ingredient(raw="1 tsp cinnamon sticks", quantity=1.0, unit="tsp", name="cinnamon sticks"),
            ],
            servings=4,
        )

        out = apply_pantry_update(
            PantryApplyInput(
                mode="consume",
                event_key="cook-spices-001",
                pantry=pantry,
                recipe=recipe,
                servings_cooked=4.0,
            )
        )
        assert out.skipped == []
        assert len(out.warnings) == 1
        assert "Cinnamon Sticks" in out.warnings[0]

        by_id = {row.id: row for row in out.applied}
        assert set(by_id.keys()) == {"p-oregano", "p-kickn", "p-cumin", "p-salt", "p-pepper", "p-vanilla"}

        assert by_id["p-oregano"].new_quantity == pytest.approx(0.0)
        assert by_id["p-oregano"].unit == "g"
        assert by_id["p-oregano"].new_in_stock is False
        assert by_id["p-oregano"].depleted is True

        assert by_id["p-kickn"].new_quantity == pytest.approx(13.6)
        assert by_id["p-kickn"].unit == "g"
        assert by_id["p-kickn"].depleted is False

        assert by_id["p-cumin"].new_quantity == pytest.approx(22.9)
        assert by_id["p-cumin"].unit == "g"

        assert by_id["p-salt"].new_quantity == pytest.approx(144.0)
        assert by_id["p-salt"].unit == "g"

        assert by_id["p-pepper"].new_quantity == pytest.approx(41.7)
        assert by_id["p-pepper"].unit == "g"

        assert by_id["p-vanilla"].new_quantity == pytest.approx(0.75)
        assert by_id["p-vanilla"].unit == "fl oz"

    def test_consume_small_spice_remainder_above_epsilon_stays_in_stock(self) -> None:
        pantry = [
            PantryRow(
                id="p-oregano",
                item="Oregano",
                aisle="Spices & Oils",
                track_qty=True,
                quantity=3.0,
                unit="g",
                in_stock=True,
            )
        ]
        # 2.5 tsp oregano = 2.5 g -> 0.5 g remaining (> 0.001 g epsilon)
        recipe = _make_recipe(
            "Light Herb Dish",
            [Ingredient(raw="2.5 tsp oregano", quantity=2.5, unit="tsp", name="oregano")],
            servings=4,
        )
        out = apply_pantry_update(
            PantryApplyInput(mode="consume", event_key="cook-small", pantry=pantry, recipe=recipe, servings_cooked=4.0)
        )
        assert out.warnings == []
        assert len(out.applied) == 1
        assert out.applied[0].new_quantity == pytest.approx(0.5)
        assert out.applied[0].new_in_stock is True
        assert out.applied[0].depleted is False

    def test_restock_with_aliases_cross_dimension_spice_and_nuts_pasta_guards(self) -> None:
        pantry = [
            PantryRow(
                id="p-oregano",
                item="Oregano",
                aisle="Spices & Oils",
                track_qty=True,
                quantity=3.0,
                unit="g",
                in_stock=True,
                aliases=["dried oregano"],
            ),
            PantryRow(
                id="p-chicken",
                item="Chicken Breast",
                aisle="Protein",
                track_qty=True,
                quantity=2.0,
                unit="lb",
                in_stock=True,
                aliases=["CHKN BRST, BNLS", "boneless skinless chicken breast"],
            ),
            PantryRow(
                id="p-nuts",
                item="Mixed Nuts",
                aisle="Grains & Dry Goods",
                track_qty=True,
                quantity=500.0,
                unit="g",
                in_stock=True,
            ),
            PantryRow(
                id="p-pasta",
                item="Pasta",
                aisle="Grains & Dry Goods",
                track_qty=True,
                quantity=2.0,
                unit="lb",
                in_stock=True,
            ),
        ]
        deltas = [
            # 2 tbsp dried oregano = 6 tsp * 1.0 g/tsp = 6.0 g -> 3.0 + 6.0 = 9.0 g (preserves g)
            PantryDelta(item="dried oregano", quantity=2.0, unit="tbsp", aisle="Spices & Oils"),
            # Receipt alias matches Chicken Breast
            PantryDelta(item="CHKN BRST, BNLS", quantity=3.0, unit="lb", aisle="Protein"),
            # Must NOT match Mixed Nuts or Pasta -> new_candidates[]
            PantryDelta(item="walnuts", quantity=8.0, unit="oz", aisle="Grains & Dry Goods"),
            PantryDelta(item="pecans", quantity=8.0, unit="oz", aisle="Grains & Dry Goods"),
            PantryDelta(item="egg noodles", quantity=12.0, unit="oz", aisle="Grains & Dry Goods"),
        ]

        out = apply_pantry_update(
            PantryApplyInput(mode="restock", event_key="restock-spices-001", pantry=pantry, deltas=deltas)
        )
        assert out.warnings == []
        by_id = {row.id: row for row in out.applied}
        assert by_id["p-oregano"].new_quantity == pytest.approx(9.0)
        assert by_id["p-oregano"].unit == "g"
        assert by_id["p-chicken"].new_quantity == pytest.approx(5.0)
        assert by_id["p-chicken"].unit == "lb"
        assert [cand.item for cand in out.new_candidates] == ["walnuts", "pecans", "egg noodles"]

    def test_restock_alias_collision_keeps_primary_row_and_emits_warning(self) -> None:
        pantry = [
            PantryRow(
                id="p-sea-salt",
                item="Sea Salt",
                aisle="Spices & Oils",
                track_qty=True,
                quantity=150.0,
                unit="g",
                in_stock=True,
                aliases=["salt"],
            ),
            PantryRow(
                id="p-salt",
                item="Salt",
                aisle="Spices & Oils",
                track_qty=True,
                quantity=50.0,
                unit="g",
                in_stock=True,
            ),
        ]
        out = apply_pantry_update(
            PantryApplyInput(
                mode="restock",
                event_key="restock-alias-col",
                pantry=pantry,
                deltas=[PantryDelta(item="salt", quantity=10.0, unit="g", aisle="Spices & Oils")],
            )
        )
        assert len(out.warnings) == 1
        assert "collides" in out.warnings[0]
        assert len(out.applied) == 1
        assert out.applied[0].id == "p-salt"
        assert out.applied[0].new_quantity == pytest.approx(60.0)
