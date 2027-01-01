"""Live check of the Stöbern sources: does each site still answer the way the parsers expect?

    mise run quellen:check

Chefkoch, Eat Smarter, Cookidoo and Food with Love are read through undocumented interfaces (docs/stoebern-quellen.md).
The tests only know hand-made answers, so a site that changes goes unnoticed there. This asks each
source for a dish and for a cake and reads one recipe with its steps from Cookidoo and Food with Love,
which both need more than the page's schema.org data. Not part of
`mise run check`: it needs the network and fails when a site is down.

QUELLEN_OHNE=chefkoch leaves sources out (comma separated). The weekly workflow needs that: Chefkoch
refuses GitHub's servers with 403, whatever the search looks like.
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path

from tischlein import webrecipe
from tischlein.config import PlanConfig
from tischlein.service import Tischlein
from tischlein.store import Store

QUERIES = {"gericht": "Lauch", "kuchen": "Apfel"}
RECIPES = {
    "Cookidoo": "https://cookidoo.de/recipes/recipe/de-DE/r285039",
    "Food with Love": "https://www.foodwithlove.de/linsenbolognese.html",
}


def main() -> int:
    failed = False
    with tempfile.TemporaryDirectory() as tmp:
        svc = Tischlein(Store(Path(tmp) / "check.db"), PlanConfig())
        skipped = {s.strip() for s in os.environ.get("QUELLEN_OHNE", "").split(",")}
        for source, site in webrecipe.SOURCES.items():
            if source in skipped:
                print(f"{'aus':6} Suche {site}: übersprungen (QUELLEN_OHNE)")
                continue
            for kind, query in QUERIES.items():
                try:
                    hits = svc.search_web(query, source, kind)
                    complete = [h for h in hits if h["name"] and h["url"].startswith("https://") and h["image"]]
                    problem = "" if len(complete) >= 5 else f"nur {len(complete)} vollständige Treffer von {len(hits)}"
                    cakes = [h for h in hits if re.search(r"(?i)kuchen|torte|tarte|strudel|muffin|streusel", h["name"])]
                    if not problem and kind == "kuchen" and len(cakes) < len(hits) / 2:
                        problem = f"nur {len(cakes)} von {len(hits)} Treffern klingen nach Kuchen"
                except ValueError as e:
                    problem = str(e.__cause__ or e)
                failed |= bool(problem)
                label = f"{site}, {webrecipe.KINDS[kind]}"
                print(f"{'FEHLER' if problem else 'ok':6} Suche {label}: {problem or f'{len(hits)} Treffer'}")
        for site, url in RECIPES.items():
            try:
                recipe = svc.web_recipe(url)
                problem = "" if recipe["steps"] and recipe["ingredients"] else "Rezept ohne Schritte oder Zutaten"
            except ValueError as e:
                problem = str(e)
            failed |= bool(problem)
            print(f"{'FEHLER' if problem else 'ok':6} {site}-Rezept mit Schritten: {problem or len(recipe['steps'])}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
