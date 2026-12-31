"""Offline fixture, parser, HTTP transport, and CLI tests for jsonld_parser and cli."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from virtual_chef.cli import main
from virtual_chef.jsonld_parser import (
    extract_recipe_from_html,
    fetch_html,
    parse_instructions,
    parse_iso_duration_minutes,
    parse_recipe_yield,
)
from virtual_chef.models import Aisle, ErrorCode, ErrorPayload, Recipe, VirtualChefError

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _read_fixture(filename: str) -> str:
    return (FIXTURES_DIR / filename).read_text(encoding="utf-8")


class TestOfflineSiteFixtures:
    """Verify extraction across >=3 vetted Recipe Sources sites completely offline."""

    def test_downshiftology_graph_and_howto_section(self) -> None:
        url = "https://downshiftology.com/recipes/mediterranean-chicken-bowl/"
        warnings: list[str] = []
        recipe = extract_recipe_from_html(_read_fixture("downshiftology.html"), source_url=url, warnings=warnings)

        assert recipe.schema_version == "1.0"
        assert recipe.title == "Sheet Pan Mediterranean Chicken & Chickpea Bowls"
        assert recipe.source_url == url
        assert recipe.servings == 4
        assert recipe.prep_time_min == 15
        assert recipe.cook_time_min == 25
        assert recipe.total_time_min == 40
        assert "Sheet Pan" in recipe.methods
        assert {"Dinner", "Easy", "Meal Prep", "High Fiber"}.issubset(set(recipe.tags))
        assert warnings == []

        assert len(recipe.ingredients) == 9
        chicken = recipe.ingredients[0]
        assert chicken.quantity == pytest.approx(1.5)
        assert chicken.unit == "lb"
        assert chicken.name == "boneless skinless chicken thighs"
        assert chicken.notes == "cut into 1-inch pieces"
        assert chicken.aisle == Aisle.PROTEIN

        chickpeas = recipe.ingredients[1]
        assert chickpeas.quantity == pytest.approx(1.0)
        assert chickpeas.unit == "can"
        assert chickpeas.name == "chickpeas"
        assert chickpeas.notes == "15 oz, drained and rinsed"
        assert chickpeas.aisle == Aisle.CANNED_JARRED

        parsley = recipe.ingredients[3]
        assert parsley.quantity == pytest.approx(0.5)
        assert parsley.unit == "cup"
        assert parsley.name == "fresh parsley"
        assert parsley.notes == "finely chopped"
        assert parsley.aisle == Aisle.PRODUCE

        pepper = recipe.ingredients[8]
        assert pepper.quantity is None
        assert pepper.unit is None
        assert pepper.name == "black pepper"
        assert pepper.aisle == Aisle.SPICES_OILS

        assert recipe.instructions == [
            "[Marinade & Prep] Preheat the oven to 425°F and line a large baking sheet with parchment paper.",
            "[Marinade & Prep] Whisk together olive oil, lemon juice, oregano, salt, and pepper; toss with chicken & chickpeas.",
            "[Roast & Assemble] Spread on the sheet pan and roast 22 to 25 minutes until chicken reaches 165°F.",
            "[Roast & Assemble] Top with cherry tomatoes and parsley; portion into meal-prep bowls.",
        ]

    def test_mediterranean_dish_graph_ranges_entities_and_hours_duration(self) -> None:
        url = "https://www.themediterraneandish.com/mediterranean-lentil-tomato-stew/"
        recipe = extract_recipe_from_html(_read_fixture("mediterranean_dish.html"), source_url=url)

        assert recipe.title == "Mediterranean Lentil & Tomato Stew (Chef's Favorite)"
        assert recipe.servings == 6
        assert recipe.prep_time_min == 20
        assert recipe.cook_time_min == 75
        assert recipe.total_time_min == 95
        assert "Stovetop" in recipe.methods
        assert {"Dinner", "Freezer", "Low Sodium", "High Fiber"}.issubset(set(recipe.tags))

        olive_oil = recipe.ingredients[0]
        assert olive_oil.quantity == pytest.approx(2.0)
        assert olive_oil.unit == "tbsp"
        assert olive_oil.name == "extra virgin olive oil"

        garlic = recipe.ingredients[2]
        assert garlic.quantity == pytest.approx(3.0)
        assert garlic.unit == "clove"
        assert garlic.name == "garlic"
        assert garlic.notes == "range 2-3, minced"

        tomatoes = recipe.ingredients[3]
        assert tomatoes.quantity == pytest.approx(1.0)
        assert tomatoes.unit == "can"
        assert tomatoes.name == "diced tomatoes"
        assert tomatoes.notes == "14.5 oz"
        assert tomatoes.aisle == Aisle.CANNED_JARRED

        flakes = recipe.ingredients[6]
        assert flakes.quantity == pytest.approx(1.0)
        assert flakes.unit == "tsp"
        assert flakes.name == "red pepper flakes"
        assert flakes.notes == "range 1/2-1"

        cumin = recipe.ingredients[7]
        assert cumin.quantity == pytest.approx(1.0)
        assert cumin.unit == "tsp"
        assert cumin.name == "ground cumin"

        assert "<strong>" not in recipe.instructions[2]
        assert "diced tomatoes" in recipe.instructions[2]
        assert recipe.instructions[3].endswith("That\u2019s it!")

    def test_eatingwell_top_level_array_type_list_p0dt_and_alternative(self) -> None:
        url = "https://www.eatingwell.com/recipe/citrus-herb-salmon-quinoa-bowl/"
        warnings: list[str] = []
        recipe = extract_recipe_from_html(_read_fixture("eatingwell.html"), source_url=url, warnings=warnings)

        assert recipe.title == "Citrus Herb Salmon & Quinoa Power Bowl"
        assert recipe.servings == 4
        assert recipe.prep_time_min == 15
        assert recipe.cook_time_min == 20
        assert recipe.total_time_min == 35
        assert "Broiled" in recipe.methods
        assert {"Dinner", "Low Sodium", "High Fiber", "Meal Prep"}.issubset(set(recipe.tags))

        quinoa = recipe.ingredients[1]
        assert quinoa.quantity == pytest.approx(0.75)
        assert quinoa.unit == "cup"
        assert quinoa.name == "quinoa"
        assert quinoa.notes == "rinsed"

        yogurt = recipe.ingredients[2]
        assert yogurt.quantity == pytest.approx(1 / 3)
        assert yogurt.aisle == Aisle.DAIRY_REFRIGERATED

        cucumber = recipe.ingredients[3]
        assert cucumber.quantity == pytest.approx(2 / 3)
        assert cucumber.name == "english cucumber"
        assert cucumber.notes == "diced"

        cayenne = recipe.ingredients[4]
        assert cayenne.quantity == pytest.approx(0.125)
        assert cayenne.unit == "tsp"

        citrus = recipe.ingredients[5]
        assert citrus.name == "lime or lemon"
        assert citrus.notes == "juiced"
        assert len(warnings) == 1
        assert "lime or lemon" in warnings[0]

        assert recipe.instructions == [
            "Cook quinoa according to package directions and fluff with a fork.",
            "Broil salmon 8 minutes until flaky.",
            "Divide quinoa, salmon, cucumber, and yogurt among 4 bowls and drizzle with citrus juice.",
        ]

    def test_budget_bytes_top_level_recipe_and_plain_string_instructions(self) -> None:
        url = "https://www.budgetbytes.com/air-fryer-turkey-meatballs/"
        recipe = extract_recipe_from_html(_read_fixture("budget_bytes.html"), source_url=url)

        assert recipe.title == "Air Fryer Turkey Meatballs & Roasted Broccoli"
        assert recipe.servings == 6
        assert recipe.prep_time_min == 10
        assert recipe.cook_time_min == 15
        assert recipe.total_time_min == 25
        assert "Air Fryer" in recipe.methods
        assert {"Dinner", "Easy", "Freezer", "Meal Prep"}.issubset(set(recipe.tags))

        turkey = recipe.ingredients[0]
        assert turkey.quantity == pytest.approx(1.5)
        assert turkey.unit == "lb"
        assert turkey.name == "ground turkey"
        assert turkey.aisle == Aisle.PROTEIN

        broccoli = recipe.ingredients[1]
        assert broccoli.quantity == pytest.approx(1.0)
        assert broccoli.notes == "16 oz"
        assert broccoli.aisle == Aisle.FROZEN

        oil = recipe.ingredients[2]
        assert oil.quantity == pytest.approx(3.0)
        assert oil.unit == "tbsp"
        assert oil.notes == "range 2-3"

        salt = recipe.ingredients[6]
        assert salt.quantity is None
        assert salt.unit is None
        assert salt.name == "salt"
        assert salt.notes == "to taste"

        assert len(recipe.instructions) == 3
        assert recipe.instructions[0].startswith("Combine turkey")


class TestParserHelpers:
    """Unit tests for ISO-8601 durations, recipeYield, instruction shapes, and error cases."""

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("PT15M", 15),
            ("PT1H30M", 90),
            ("P0DT45M", 45),
            ("P1DT2H30M", 1590),
            ("PT0M", 0),
            ("PT90S", 2),
            ("pt20m", 20),
            ("PT", None),
            ("30 minutes", None),
            ("", None),
            (None, None),
            (45, None),
        ],
    )
    def test_parse_iso_duration_minutes(self, raw: object, expected: int | None) -> None:
        assert parse_iso_duration_minutes(raw) == expected

    def test_parse_recipe_yield_variants(self) -> None:
        assert parse_recipe_yield(4) == 4
        assert parse_recipe_yield(4.5) == 4.5
        assert parse_recipe_yield("Makes 6") == 6
        assert parse_recipe_yield("4½ servings") == 4.5
        assert parse_recipe_yield(["about 8", "8 servings"]) == 8
        assert parse_recipe_yield(None) is None

        warnings: list[str] = []
        assert parse_recipe_yield("a few handfuls", warnings=warnings) is None
        assert len(warnings) == 1

    def test_parse_instructions_mixed_shapes(self) -> None:
        mixed: list[object] = [
            "  <p>Preheat oven &amp; prep pan.</p> ",
            {"@type": "HowToStep", "text": "Mix dry ingredients."},
            {"@type": "HowToStep", "name": "Fold in berries."},
            {
                "@type": "HowToSection",
                "name": "Sauce",
                "itemListElement": [{"@type": "HowToStep", "text": "Simmer 10 min."}],
            },
        ]
        assert parse_instructions(mixed) == [
            "Preheat oven & prep pan.",
            "Mix dry ingredients.",
            "Fold in berries.",
            "[Sauce] Simmer 10 min.",
        ]

    def test_malformed_jsonld_skipped_and_missing_recipe_errors(self) -> None:
        html_no_recipe = """
        <html><head>
          <script type="application/ld+json">{ invalid json</script>
          <script type="application/ld+json">{"@type": "Organization", "name": "Example"}</script>
        </head><body></body></html>
        """
        with pytest.raises(VirtualChefError) as exc_info:
            extract_recipe_from_html(html_no_recipe, source_url="https://example.com/nope")
        assert exc_info.value.error_code == ErrorCode.RECIPE_NOT_FOUND
        assert exc_info.value.url == "https://example.com/nope"

    def test_missing_title_raises_schema_error(self) -> None:
        html_missing_name = """
        <html><head>
          <script type="application/ld+json">{"@type": "Recipe", "recipeIngredient": ["1 cup rice"]}</script>
        </head><body></body></html>
        """
        with pytest.raises(VirtualChefError) as exc_info:
            extract_recipe_from_html(html_missing_name, source_url="https://example.com/noname")
        assert exc_info.value.error_code == ErrorCode.SCHEMA_ERROR


class TestFetchHtmlOfflineMock:
    """Test HTTP fetching edge cases completely offline using httpx.MockTransport."""

    def test_fetch_html_success_and_user_agent(self) -> None:
        seen_headers: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen_headers.update(dict(request.headers))
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text="<html><body>ok</body></html>",
            )

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            body = fetch_html("https://example.com/recipe", client=client)

        assert "<html>" in body
        assert "virtual-chef" in seen_headers.get("user-agent", "")

    def test_fetch_html_non_html_content_type(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, headers={"content-type": "application/json"}, text="{}")

        with (
            httpx.Client(transport=httpx.MockTransport(handler)) as client,
            pytest.raises(VirtualChefError) as exc_info,
        ):
            fetch_html("https://example.com/api", client=client)
        assert exc_info.value.error_code == ErrorCode.NOT_HTML

    def test_fetch_html_http_status_error(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(404, headers={"content-type": "text/html"}, text="Not Found")

        with (
            httpx.Client(transport=httpx.MockTransport(handler)) as client,
            pytest.raises(VirtualChefError) as exc_info,
        ):
            fetch_html("https://example.com/missing", client=client)
        assert exc_info.value.error_code == ErrorCode.HTTP_ERROR

    def test_fetch_html_timeout(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out", request=request)

        with (
            httpx.Client(transport=httpx.MockTransport(handler)) as client,
            pytest.raises(VirtualChefError) as exc_info,
        ):
            fetch_html("https://example.com/slow", client=client)
        assert exc_info.value.error_code == ErrorCode.TIMEOUT


class TestCliIngest:
    """End-to-end offline tests for `virtual-chef ingest`."""

    def test_cli_ingest_html_file_outputs_valid_recipe_json(self, capsys: pytest.CaptureFixture[str]) -> None:
        url = "https://downshiftology.com/recipes/mediterranean-chicken-bowl/"
        fixture = FIXTURES_DIR / "downshiftology.html"
        exit_code = main(["ingest", url, "--html-file", str(fixture)])

        captured = capsys.readouterr()
        assert exit_code == 0
        assert captured.err == ""
        parsed = Recipe.model_validate_json(captured.out)
        assert parsed.title == "Sheet Pan Mediterranean Chicken & Chickpea Bowls"
        assert parsed.source_url == url
        assert len(parsed.ingredients) == 9

        raw_dict = json.loads(captured.out)
        assert set(raw_dict.keys()) == {
            "schema_version",
            "title",
            "source_url",
            "servings",
            "prep_time_min",
            "cook_time_min",
            "total_time_min",
            "ingredients",
            "instructions",
            "tags",
            "methods",
        }

    def test_cli_ingest_missing_file_emits_error_payload(self, capsys: pytest.CaptureFixture[str]) -> None:
        exit_code = main(["ingest", "https://example.com/r", "--html-file", "/nonexistent/file.html"])
        captured = capsys.readouterr()
        assert exit_code == 1
        assert captured.out == ""
        payload = ErrorPayload.model_validate_json(captured.err)
        assert payload.error_code == ErrorCode.INVALID_INPUT
        assert payload.url == "https://example.com/r"

    def test_cli_ingest_invalid_url_emits_error_payload(self, capsys: pytest.CaptureFixture[str]) -> None:
        exit_code = main(["ingest", "not-a-url", "--html-file", str(FIXTURES_DIR / "downshiftology.html")])
        captured = capsys.readouterr()
        assert exit_code == 1
        assert captured.out == ""
        payload = ErrorPayload.model_validate_json(captured.err)
        assert payload.error_code == ErrorCode.INVALID_INPUT

    def test_cli_ingest_no_recipe_emits_error_payload(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        empty_html = tmp_path / "empty.html"
        empty_html.write_text("<html><body>No recipe here</body></html>", encoding="utf-8")
        exit_code = main(["ingest", "https://example.com/empty", "--html-file", str(empty_html)])
        captured = capsys.readouterr()
        assert exit_code == 1
        assert captured.out == ""
        payload = ErrorPayload.model_validate_json(captured.err)
        assert payload.error_code == ErrorCode.RECIPE_NOT_FOUND
        assert payload.url == "https://example.com/empty"
