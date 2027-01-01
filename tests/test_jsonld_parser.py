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
    """Verify extraction across 4 real saved HTML captures from vetted Recipe Sources sites."""

    def test_downshiftology_real_capture(self) -> None:
        url = "https://downshiftology.com/recipes/greek-sheet-pan-chicken/"
        warnings: list[str] = []
        recipe = extract_recipe_from_html(_read_fixture("downshiftology.html"), source_url=url, warnings=warnings)

        assert recipe.schema_version == "1.0"
        assert recipe.title == "Greek Sheet Pan Chicken Dinner"
        assert recipe.source_url == url
        assert recipe.servings == 6
        assert recipe.prep_time_min == 15
        assert recipe.cook_time_min == 45
        assert recipe.total_time_min == 60
        assert "Sheet Pan" in recipe.methods
        assert {"Dinner", "Easy"}.issubset(set(recipe.tags))
        assert len(recipe.ingredients) == 16
        assert len(recipe.instructions) >= 5

        oil = recipe.ingredients[0]
        assert oil.quantity == pytest.approx(0.5)
        assert oil.unit == "cup"
        assert oil.name == "olive oil"
        assert oil.aisle == Aisle.SPICES_OILS

        lemon = recipe.ingredients[1]
        assert lemon.quantity == pytest.approx(1.0)
        assert lemon.unit is None
        assert lemon.name == "lemon"
        assert lemon.notes == "juiced (about 3 tablespoons)"
        assert lemon.aisle == Aisle.PRODUCE

        garlic = recipe.ingredients[2]
        assert garlic.quantity == pytest.approx(4.0)
        assert garlic.unit is None
        assert garlic.name == "garlic cloves"
        assert garlic.notes == "minced"
        assert garlic.aisle == Aisle.PRODUCE

        chicken = recipe.ingredients[8]
        assert chicken.quantity == pytest.approx(6.0)
        assert chicken.unit is None
        assert chicken.name == "chicken thighs"
        assert chicken.notes == "bone-in, skin-on"
        assert chicken.aisle == Aisle.PROTEIN

        tomatoes = recipe.ingredients[12]
        assert "cherry or grape tomatoes" in tomatoes.name
        assert any("cherry or grape tomatoes" in w for w in warnings)

        parsley = recipe.ingredients[15]
        assert parsley.quantity == pytest.approx(2.0)
        assert parsley.unit == "tbsp"
        assert parsley.name == "fresh parsley"
        assert parsley.notes == "finely chopped"
        assert parsley.aisle == Aisle.PRODUCE

    def test_mediterranean_dish_real_capture(self) -> None:
        url = "https://www.themediterraneandish.com/creamy-chickpeas-with-spinach-and-feta/"
        recipe = extract_recipe_from_html(_read_fixture("mediterranean_dish.html"), source_url=url)

        assert recipe.title == "Creamy Chickpea Skillet with Spinach and Feta"
        assert recipe.source_url == url
        assert recipe.servings == 4
        assert recipe.prep_time_min == 10
        assert recipe.cook_time_min == 20
        assert recipe.total_time_min == 30
        assert "Stovetop" in recipe.methods
        assert "Dinner" in recipe.tags
        assert len(recipe.ingredients) == 15
        assert len(recipe.instructions) >= 6

        onion = recipe.ingredients[1]
        assert onion.quantity == pytest.approx(1.0)
        assert onion.unit is None
        assert onion.name == "medium yellow onion"
        assert onion.notes == "chopped"
        assert onion.aisle == Aisle.PRODUCE

        salt = recipe.ingredients[2]
        assert salt.quantity is None
        assert salt.unit is None
        assert salt.name == "kosher salt"
        assert salt.aisle == Aisle.SPICES_OILS

        garlic = recipe.ingredients[3]
        assert garlic.quantity == pytest.approx(4.0)
        assert garlic.unit is None
        assert garlic.name == "garlic cloves"
        assert garlic.notes == "minced"
        assert garlic.aisle == Aisle.PRODUCE

        broth = recipe.ingredients[9]
        assert broth.quantity == pytest.approx(1.25)
        assert broth.unit == "cup"
        assert broth.name == "low-sodium vegetable broth"
        assert broth.aisle == Aisle.CANNED_JARRED

        yogurt = recipe.ingredients[12]
        assert yogurt.quantity == pytest.approx(0.5)
        assert yogurt.unit == "cup"
        assert yogurt.name == "whole-milk greek yogurt"
        assert yogurt.notes == "at room temperature"
        assert yogurt.aisle == Aisle.DAIRY_REFRIGERATED

    def test_budget_bytes_real_capture(self) -> None:
        url = "https://www.budgetbytes.com/greek-turkey-rice-skillet/"
        recipe = extract_recipe_from_html(_read_fixture("budget_bytes.html"), source_url=url)

        assert recipe.title == "Greek Turkey and Rice Skillet"
        assert recipe.source_url == url
        assert recipe.servings == 4
        assert recipe.prep_time_min == 5
        assert recipe.cook_time_min == 30
        assert recipe.total_time_min == 35
        assert "Stovetop" in recipe.methods
        assert {"Dinner", "Easy"}.issubset(set(recipe.tags))
        assert len(recipe.ingredients) == 14
        assert len(recipe.instructions) >= 5

        garlic = recipe.ingredients[1]
        assert garlic.quantity == pytest.approx(2.0)
        assert garlic.unit == "clove"
        assert garlic.name == "garlic"
        assert garlic.notes == "minced, $0.16"
        assert garlic.aisle == Aisle.PRODUCE

        turkey = recipe.ingredients[2]
        assert turkey.quantity == pytest.approx(19.0)
        assert turkey.unit == "oz"
        assert turkey.name == "ground turkey"
        assert turkey.notes == "97% lean, $4.59"
        assert turkey.aisle == Aisle.PROTEIN

        spinach = recipe.ingredients[7]
        assert spinach.quantity == pytest.approx(0.25)
        assert spinach.unit == "lb"
        assert spinach.name == "frozen cut leaf spinach"
        assert spinach.notes == "$0.42"
        assert spinach.aisle == Aisle.FROZEN

        sun_dried = recipe.ingredients[8]
        assert sun_dried.quantity == pytest.approx(1 / 3)
        assert sun_dried.unit == "cup"
        assert sun_dried.name == "sun dried tomato halves"
        assert sun_dried.notes == "about 7 pcs, sliced, $1.00"
        assert sun_dried.aisle == Aisle.CANNED_JARRED

    def test_twosleevers_real_capture_howto_section_and_ranges(self) -> None:
        url = "https://twosleevers.com/instant-pot-butter-chicken/"
        recipe = extract_recipe_from_html(_read_fixture("twosleevers.html"), source_url=url)

        assert recipe.title.startswith("Instant Pot Butter Chicken")
        assert recipe.source_url == url
        assert recipe.servings == 4
        assert recipe.prep_time_min == 5
        assert recipe.cook_time_min == 20
        assert recipe.total_time_min == 25
        assert "Instant Pot" in recipe.methods
        assert len(recipe.ingredients) == 15
        assert len(recipe.instructions) >= 8
        assert recipe.instructions[0].startswith("[Instant Pot instructions]")

        garlic = recipe.ingredients[1]
        assert garlic.quantity == pytest.approx(6.0)
        assert garlic.unit == "clove"
        assert garlic.name == "garlic"
        assert garlic.notes == "range 5-6"
        assert garlic.aisle == Aisle.PRODUCE

        ginger = recipe.ingredients[2]
        assert ginger.quantity == pytest.approx(2.0)
        assert ginger.unit == "tsp"
        assert ginger.name == "ginger"
        assert ginger.notes == "range 1-2, minced"
        assert ginger.aisle == Aisle.PRODUCE

        cream = recipe.ingredients[12]
        assert cream.quantity == pytest.approx(4.0)
        assert cream.unit == "oz"
        assert cream.name == "heavy cream"
        assert cream.notes == "use full-fat coconut milk if dairy free"
        assert cream.aisle == Aisle.DAIRY_REFRIGERATED

        cilantro = recipe.ingredients[14]
        assert cilantro.quantity == pytest.approx(0.5)
        assert cilantro.unit == "cup"
        assert cilantro.name == "cilantro"
        assert cilantro.notes == "range 1/4-1/2, chopped"
        assert cilantro.aisle == Aisle.PRODUCE


class TestSchemaShapesAndSanitization:
    """Verify top-level Recipe, @type lists, plain-string instructions, entities, and error safety."""

    def test_top_level_recipe_plain_string_instructions_and_container_size(self) -> None:
        html_doc = """
        <!DOCTYPE html>
        <html><head>
          <script type="application/ld+json">
          {
            "@context": "https://schema.org",
            "@type": "Recipe",
            "name": "Chef&#x27;s Tomato &amp; Bean Skillet",
            "recipeYield": 4,
            "prepTime": "P0Y0M0DT10M",
            "cookTime": "P0DT25M",
            "totalTime": "PT35M",
            "recipeIngredient": [
              "1 (14.5 oz) can diced tomatoes",
              "1 1/2 cups black beans",
              "1/0 cup water",
              "salt to taste"
            ],
            "recipeInstructions": "Saut&eacute; aromatics until &lt;1/4 inch thick and &gt;165&deg;F.\\nSimmer 20 minutes."
          }
          </script>
        </head><body></body></html>
        """
        recipe = extract_recipe_from_html(html_doc, source_url="https://example.com/skillet")
        assert recipe.title == "Chef's Tomato & Bean Skillet"
        assert recipe.servings == 4
        assert recipe.prep_time_min == 10
        assert recipe.cook_time_min == 25
        assert recipe.total_time_min == 35

        assert recipe.ingredients[0].quantity == pytest.approx(1.0)
        assert recipe.ingredients[0].unit == "can"
        assert recipe.ingredients[0].name == "diced tomatoes"
        assert recipe.ingredients[0].notes == "14.5 oz"
        assert recipe.ingredients[2].quantity is None
        assert recipe.ingredients[2].name == "1/0 cup water"

        assert recipe.instructions == [
            "Sauté aromatics until <1/4 inch thick and >165°F.",
            "Simmer 20 minutes.",
        ]

    def test_top_level_array_and_type_list_with_multiple_jsonld_scripts(self) -> None:
        html_doc = """
        <html><head>
          <script type="application/ld+json">{"@type": "WebSite", "name": "Site"}</script>
          <script type="application/ld+json">
          [
            {
              "@type": ["Recipe", "Article"],
              "name": "Citrus Bowl",
              "recipeYield": "Makes 4",
              "recipeIngredient": ["1 lime or lemon, juiced"],
              "recipeInstructions": [
                {"@type": "HowToStep", "name": "Assemble bowl."},
                {"@type": "HowToStep", "text": "Drizzle citrus.", "itemListElement": []},
                {"@type": "HowToStep", "text": "Serve immediately.", "itemListElement": null}
              ]
            }
          ]
          </script>
        </head><body></body></html>
        """
        warnings: list[str] = []
        recipe = extract_recipe_from_html(html_doc, source_url="https://example.com/bowl", warnings=warnings)
        assert recipe.title == "Citrus Bowl"
        assert recipe.servings == 4
        assert recipe.ingredients[0].name == "lime or lemon"
        assert len(warnings) == 1
        assert recipe.instructions == [
            "Assemble bowl.",
            "Drizzle citrus.",
            "Serve immediately.",
        ]


class TestParserHelpers:
    """Unit tests for ISO-8601 durations, recipeYield, instruction shapes, and error cases."""

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("PT15M", 15),
            ("PT1H30M", 90),
            ("P0DT45M", 45),
            ("P0Y0M0DT30M", 30),
            ("P1DT2H30M", 1590),
            ("PT0M", 0),
            ("P0D", 0),
            ("PT90S", 2),
            ("pt20m", 20),
            ("P0DT", None),
            ("P1DT", None),
            ("P1Y", None),
            ("P2M", None),
            ("PT", None),
            ("P", None),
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
        assert parse_recipe_yield(True) is None

        warnings: list[str] = []
        assert parse_recipe_yield("a few handfuls", warnings=warnings) is None
        assert len(warnings) == 1

    def test_parse_instructions_mixed_shapes(self) -> None:
        mixed: list[object] = [
            "  <p>Preheat oven &amp; prep pan.</p> ",
            {"@type": "HowToStep", "text": "Cook until &lt;1/4 inch thick and &gt;165&deg;F."},
            {"@type": "HowToStep", "name": "Fold in berries."},
            {"@type": "HowToStep", "text": "Keep step even with empty list.", "itemListElement": []},
            {
                "@type": "HowToSection",
                "name": "Sauce",
                "itemListElement": [{"@type": "HowToStep", "text": "Simmer 10 min."}],
            },
        ]
        assert parse_instructions(mixed) == [
            "Preheat oven & prep pan.",
            "Cook until <1/4 inch thick and >165°F.",
            "Fold in berries.",
            "Keep step even with empty list.",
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

    def test_fetch_html_invalid_url_port(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, headers={"content-type": "text/html"}, text="ok")

        with (
            httpx.Client(transport=httpx.MockTransport(handler)) as client,
            pytest.raises(VirtualChefError) as exc_info,
        ):
            fetch_html("https://example.com:99999/recipe", client=client)
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT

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
        url = "https://downshiftology.com/recipes/greek-sheet-pan-chicken/"
        fixture = FIXTURES_DIR / "downshiftology.html"
        exit_code = main(["ingest", url, "--html-file", str(fixture)])

        captured = capsys.readouterr()
        assert exit_code == 0
        assert captured.err == ""
        parsed = Recipe.model_validate_json(captured.out)
        assert parsed.title == "Greek Sheet Pan Chicken Dinner"
        assert parsed.source_url == url
        assert len(parsed.ingredients) == 16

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

    def test_cli_argparse_errors_emit_structured_json(self, capsys: pytest.CaptureFixture[str]) -> None:
        exit_code = main(["ingest"])
        captured = capsys.readouterr()
        assert exit_code == 1
        assert captured.out == ""
        payload = ErrorPayload.model_validate_json(captured.err)
        assert payload.error_code == ErrorCode.INVALID_INPUT

        exit_code_flag = main(["ingest", "https://example.com/r", "--bogus-flag"])
        captured_flag = capsys.readouterr()
        assert exit_code_flag == 1
        assert captured_flag.out == ""
        payload_flag = ErrorPayload.model_validate_json(captured_flag.err)
        assert payload_flag.error_code == ErrorCode.INVALID_INPUT

    def test_cli_ingest_non_utf8_html_file_emits_error_payload(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        bad_bytes = tmp_path / "latin1.html"
        bad_bytes.write_bytes(b"\xff\xfe\x80<html></html>")
        exit_code = main(["ingest", "https://example.com/r", "--html-file", str(bad_bytes)])
        captured = capsys.readouterr()
        assert exit_code == 1
        assert captured.out == ""
        payload = ErrorPayload.model_validate_json(captured.err)
        assert payload.error_code == ErrorCode.INVALID_INPUT
        assert payload.url == "https://example.com/r"

    def test_cli_ingest_missing_file_emits_error_payload(self, capsys: pytest.CaptureFixture[str]) -> None:
        exit_code = main(["ingest", "https://example.com/r", "--html-file", "/nonexistent/file.html"])
        captured = capsys.readouterr()
        assert exit_code == 1
        assert captured.out == ""
        payload = ErrorPayload.model_validate_json(captured.err)
        assert payload.error_code == ErrorCode.INVALID_INPUT
        assert payload.url == "https://example.com/r"

    def test_cli_ingest_invalid_url_and_bad_port_emit_error_payload(self, capsys: pytest.CaptureFixture[str]) -> None:
        for bad_url in ("not-a-url", "https://example.com:99999/recipe"):
            exit_code = main(["ingest", bad_url, "--html-file", str(FIXTURES_DIR / "downshiftology.html")])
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
