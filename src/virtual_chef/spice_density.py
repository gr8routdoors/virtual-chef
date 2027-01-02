"""Curated deterministic dry spice, seasoning, and pantry-leavener densities (g per US tsp).

Values are sourced from USDA FoodData Central (Foundation/SR Legacy) for single spices
and manufacturer nutrition facts (converting labeled 1/4 tsp gram servings x 4) for
commercial seasoning blends. Entries are intentionally limited to explicitly vetted
spices, seasonings, and teaspoon-measured pantry staples; unmapped items never fall back
to guessed cross-dimension conversions.
"""

from __future__ import annotations

from decimal import Decimal

# Canonical normalized ingredient keys (lowercase, ASCII apostrophe, ASCII-folded diacritics,
# singularized final token matching ``normalize_ingredient_name``) -> grams per US teaspoon.
SPICE_GRAMS_PER_TSP: dict[str, Decimal] = {
    # Seeded Notion Pantry spices, seasonings & teaspoon-measured Spices & Oils staples
    "adobo": Decimal("4.0"),  # Goya/Badia Adobo label: 1/4 tsp = 1.0 g
    "adobo seasoning": Decimal("4.0"),
    "black pepper": Decimal("2.3"),  # USDA FDC 170931 (ground black pepper)
    "cajun seasoning": Decimal("3.2"),  # Commercial Cajun blend: 1/4 tsp = 0.8 g
    "cayenne": Decimal("1.8"),  # USDA FDC 170932 (red/cayenne pepper)
    "cayenne pepper": Decimal("1.8"),
    "chili powder": Decimal("2.7"),  # USDA FDC 171319
    "cinnamon": Decimal("2.6"),  # USDA FDC 171320 (ground cinnamon)
    "clove": Decimal("2.1"),  # USDA FDC 171321 (ground cloves; volume<->weight only)
    "coconut oil": Decimal("4.53"),  # USDA FDC 171412 (13.6 g/tbsp / 3)
    "cumin": Decimal("2.1"),  # USDA FDC 170923 (ground cumin)
    "cumin seed": Decimal("2.1"),
    "curry": Decimal("2.0"),  # USDA FDC 170924 (curry powder)
    "curry powder": Decimal("2.0"),
    "garlic powder": Decimal("3.1"),  # USDA FDC 171325
    "ginger powder": Decimal("1.8"),  # USDA FDC 170926 (ground ginger)
    "ground ginger": Decimal("1.8"),
    "honey": Decimal("7.0"),  # USDA FDC 169640 (21.0 g/tbsp / 3)
    "italian herb": Decimal("1.0"),  # Dried leafy herb blend (oregano/basil/thyme)
    "italian herb seasoning": Decimal("1.0"),
    "italian seasoning": Decimal("1.0"),
    "jamaican jerk seasoning": Decimal("3.0"),  # Dry jerk seasoning: 1/4 tsp = 0.75 g
    "jerk seasoning": Decimal("3.0"),
    "kick'n chicken": Decimal("3.2"),  # Weber Kick'n Chicken label: 1/4 tsp = 0.8 g
    "kick'n chicken seasoning": Decimal("3.2"),
    "kickn chicken": Decimal("3.2"),
    "kosher salt": Decimal("4.8"),  # Morton kosher salt (~4.8 g/tsp)
    "lemon pepper": Decimal("3.6"),  # McCormick Lemon Pepper label: 1/4 tsp = 0.9 g
    "lemon pepper seasoning": Decimal("3.6"),
    "montreal steak seasoning": Decimal("3.2"),  # McCormick Montreal Steak label: 1/4 tsp = 0.8 g
    "n'orleans cajun": Decimal("3.2"),  # Commercial Cajun blend: 1/4 tsp = 0.8 g
    "n'orleans cajun seasoning": Decimal("3.2"),
    "nutmeg": Decimal("2.2"),  # USDA FDC 171326 (ground nutmeg)
    "onion powder": Decimal("2.4"),  # USDA FDC 171327
    "orange sazon": Decimal("4.0"),  # Sazon seasoning: 1/4 tsp = 1.0 g
    "oregano": Decimal("1.0"),  # USDA FDC 171328 (dried oregano)
    "paprika": Decimal("2.3"),  # USDA FDC 171329
    "smoked paprika": Decimal("2.3"),
    "sweet paprika": Decimal("2.3"),
    "hot paprika": Decimal("2.3"),
    "sage": Decimal("0.7"),  # USDA FDC 170935 (ground/dried sage)
    "rubbed sage": Decimal("0.7"),
    "salt": Decimal("6.0"),  # USDA FDC 173468 (table/fine salt)
    "sea salt": Decimal("6.0"),
    "table salt": Decimal("6.0"),
    "sazon": Decimal("4.0"),  # Sazon seasoning: 1/4 tsp = 1.0 g
    "sazon seasoning": Decimal("4.0"),
    "seafood magic": Decimal("3.2"),  # Chef Paul Seafood Magic label: 1/4 tsp = 0.8 g
    "seafood magic seasoning": Decimal("3.2"),
    "turmeric": Decimal("3.0"),  # USDA FDC 172231 (ground turmeric)
    "white pepper": Decimal("2.4"),  # USDA FDC 170934 (ground white pepper)
    "whole clove": Decimal("2.0"),  # Whole cloves (volume<->weight only)
    # Seeded teaspoon-measured baking staples stored in grams
    "baking powder": Decimal("4.6"),  # USDA FDC 172803
    "baking soda": Decimal("4.6"),  # USDA FDC 175040
    "cocoa powder": Decimal("1.8"),  # USDA FDC 169593 (5.4 g/tbsp / 3)
    "unsweetened cocoa powder": Decimal("1.8"),
    # Additional common culinary dry spices and herbs (USDA FoodData Central)
    "allspice": Decimal("1.9"),  # USDA FDC 171315
    "cardamom": Decimal("2.0"),  # USDA FDC 170919
    "celery salt": Decimal("4.5"),
    "celery seed": Decimal("2.0"),  # USDA FDC 170920
    "chili flake": Decimal("1.8"),
    "chinese five spice": Decimal("2.5"),
    "coriander": Decimal("1.8"),  # USDA FDC 170922
    "crushed red pepper": Decimal("1.8"),
    "dill weed": Decimal("1.0"),  # USDA FDC 171323
    "dried basil": Decimal("0.7"),  # USDA FDC 171317
    "dried dill": Decimal("1.0"),
    "dried marjoram": Decimal("0.6"),  # USDA FDC 170928
    "dried parsley": Decimal("0.5"),  # USDA FDC 171330
    "dried rosemary": Decimal("1.2"),  # USDA FDC 170934
    "dried tarragon": Decimal("0.6"),  # USDA FDC 170937
    "dried thyme": Decimal("1.0"),  # USDA FDC 170938
    "dry mustard": Decimal("2.0"),
    "fennel seed": Decimal("2.0"),  # USDA FDC 171324
    "five spice": Decimal("2.5"),
    "five spice powder": Decimal("2.5"),
    "garam masala": Decimal("2.0"),
    "ground mustard": Decimal("2.0"),
    "herbes de provence": Decimal("1.0"),
    "marjoram": Decimal("0.6"),
    "mustard powder": Decimal("2.0"),
    "old bay": Decimal("3.0"),
    "old bay seasoning": Decimal("3.0"),
    "red pepper flake": Decimal("1.8"),
    "rosemary": Decimal("1.2"),
    "taco seasoning": Decimal("3.0"),
    "tarragon": Decimal("0.6"),
    "thyme": Decimal("1.0"),
}
