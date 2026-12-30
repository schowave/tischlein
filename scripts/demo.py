"""Demo data for local development, screenshots and the README GIF: made-up recipes and a few weeks.

    mise run demo
    uv run --frozen python scripts/demo.py data-demo [--fotos <ordner mit jpg>]
    TISCHLEIN_DB=data-demo/tischlein.db uv run --frozen tischlein serve --port 8091

What it fills, relative to today, so every page has something to show:
- recipes for every theme day, the extra themes, Neu candidates and one without a theme;
  some need preparing (thawing, soaking), two have a comma in their name
- two weeks back and last week: approved and rated, with a Nachtrag, a free day, a Neu dish
  that joined the rotation (Rückblick, cooldown, weights)
- this week: approved, a Reste-Tag, a dish chosen by hand for six on Wednesday, the Neu dish still to be rated,
  the shopping list partly ticked
- next week: a draft waiting for approval

No Paprika account and no LLM: nothing leaves the machine. Photos are optional; with --fotos the
first .jpg files (sorted by name) become the photos of the first recipes. Never point this at real data.
"""

from __future__ import annotations

import argparse
import random
import shutil
from datetime import date, timedelta
from pathlib import Path

from tischlein.config import load_config
from tischlein.paprika import recipe_from_json
from tischlein.planner import week_start_of
from tischlein.service import Tischlein
from tischlein.store import Store

KID = "Kinder-OK"
MAIN = "Hauptspeisen"

# (name, categories, servings, ingredients); photos are matched in this order
RECIPES = [
    # Mo: Hähnchen
    (
        "Hähnchen-Curry mit Reis",
        ["Hähnchen", MAIN, KID],
        "4",
        "600 g Hähnchenbrust\n2 Zwiebel(n)\n1 Zehe/n Knoblauch\n400 ml Kokosmilch\n2 EL Currypulver\n250 g Basmati",
    ),
    (
        "Hähnchenschenkel vom Blech mit Kartoffeln",
        ["Hähnchen", MAIN, KID],
        "4",
        "8 Hähnchenschenkel\n1 kg Kartoffeln\n2 Paprika\n1 Zwiebel(n)\n2 EL Olivenöl\n1 TL Paprikapulver",
    ),
    (
        "Hähnchen-Gyros mit Tzatziki",
        ["Hähnchen", MAIN],
        "4",
        "600 g Hähnchenbrust\n500 g Joghurt\n1 Gurke\n2 Zehe/n Knoblauch\n4 Fladenbrot\n1 Zwiebel(n)",
    ),
    (
        "Hähnchen-Nuggets mit Erbsenpüree",
        ["Hähnchen", MAIN, KID],
        "4",
        "500 g Hähnchenbrust\n2 Ei(er)\n100 g Paniermehl\n500 g TK-Erbsen\n500 g Kartoffeln\n100 ml Milch",
    ),
    # Di: Hülsenfrüchte
    (
        "Rotes Linsen-Dal",
        ["Hülsenfrüchte", MAIN, KID],
        "4",
        "250 g rote Linsen\n1 Zwiebel(n)\n2 Zehe/n Knoblauch\n1 Dose stückige Tomaten\n"
        "200 ml Kokosmilch\n1 Stück Ingwer",
    ),
    (
        "Chili sin Carne",
        ["Hülsenfrüchte", MAIN, KID],
        "4",
        "2 Dose Kidneybohnen\n1 Dose Mais\n2 Dose stückige Tomaten\n2 Zwiebel(n)\n2 Paprika\n1 TL Kreuzkümmel",
    ),
    (
        "Kichererbsen-Eintopf mit Spinat",
        ["Hülsenfrüchte", MAIN],
        "4",
        "250 g getrocknete Kichererbsen\n300 g Blattspinat\n1 Dose stückige Tomaten\n1 Zwiebel(n)\n"
        "2 Zehe/n Knoblauch\n800 ml Gemüsebrühe",
    ),
    (
        "Linsen mit Spätzle und Saitenwürstle",
        ["Hülsenfrüchte", MAIN, KID],
        "4",
        "250 g Tellerlinsen\n500 g Spätzle\n4 Saitenwürstle\n1 Bund Suppengrün\n2 EL Essig",
    ),
    # Mi: Fisch
    (
        "Backfisch mit Kartoffelecken",
        ["Fisch", MAIN, KID],
        "2 Portion/en",
        "300 g Seelachsfilet\n500 g Kartoffeln\n1 Ei(er)\n50 g Paniermehl\n1 Zitrone(n)",
    ),
    (
        "Lachs aus dem Ofen mit Brokkoli",
        ["Fisch", MAIN, KID],
        "4",
        "600 g TK-Lachsfilet\n500 g Brokkoli\n250 g Basmati\n1 Zitrone(n)\n200 g Crème fraîche",
    ),
    (
        "Fischstäbchen mit Kartoffelsalat",
        ["Fisch", MAIN, KID],
        "4",
        "20 Fischstäbchen\n1 kg festkochende Kartoffeln\n1 Gurke\n1 Zwiebel(n)\n3 EL Essig\n200 ml Gemüsebrühe",
    ),
    (
        "Seelachs, Rahmspinat und Salzkartoffeln",
        ["Fisch", MAIN, KID],
        "4",
        "600 g Seelachsfilet\n1 kg Kartoffeln\n600 g TK-Rahmspinat\n1 Zitrone(n)\n30 g Butter",
    ),
    (
        "Garnelen-Risotto",
        ["Fisch", "Pasta/Reis", MAIN],
        "4",
        "300 g Risottoreis\n250 g Garnelen\n1 Zwiebel(n)\n100 ml Weißwein\n50 g Parmesan\n1 l Gemüsebrühe",
    ),
    # Do: Eier/Quark (also the Neu-Slot)
    (
        "Kaiserschmarrn mit Apfelmus",
        ["Eier/Quark", MAIN, KID],
        "4",
        "4 Ei(er)\n250 ml Milch\n150 g Mehl\n1 Glas Apfelmus\n30 g Butter",
    ),
    (
        "Spinat, Spiegelei und Salzkartoffeln",
        ["Eier/Quark", MAIN, KID],
        "4",
        "1 kg Kartoffeln\n600 g TK-Rahmspinat\n8 Ei(er)\n30 g Butter",
    ),
    (
        "Quarkkeulchen mit Kompott",
        ["Eier/Quark", MAIN, KID],
        "4",
        "500 g Magerquark\n500 g gekochte Kartoffeln\n2 Ei(er)\n80 g Mehl\n1 Glas Sauerkirschen",
    ),
    (
        "Shakshuka mit Fladenbrot",
        ["Eier/Quark", MAIN],
        "4",
        "8 Ei(er)\n2 Dose stückige Tomaten\n2 Paprika\n1 Zwiebel(n)\n1 TL Kreuzkümmel\n1 Fladenbrot\n100 g Feta",
    ),
    # Fr: Pasta/Reis
    (
        "Spaghetti Bolognese",
        ["Pasta/Reis", "Fleisch", MAIN, KID],
        "4",
        "500 g Spaghetti\n400 g Rinderhack\n1 Zwiebel(n)\n2 Karotte(n)\n1 Dose passierte Tomaten\n50 g Parmesan",
    ),
    (
        "Nudeln mit Tomaten-Mascarpone-Soße",
        ["Pasta/Reis", MAIN, KID],
        "4",
        "500 g Penne\n250 g Mascarpone\n1 Dose passierte Tomaten\n1 Zwiebel(n)\n1 Bund Basilikum",
    ),
    (
        "Gemüse-Paella",
        ["Pasta/Reis", MAIN],
        "4",
        "300 g Paellareis\n2 Paprika\n1 Zucchini\n200 g TK-Erbsen\n1 Zwiebel(n)\n1 l Gemüsebrühe\n1 Döschen Safran",
    ),
    (
        "Käsespätzle mit Röstzwiebeln",
        ["Pasta/Reis", MAIN, KID],
        "4",
        "750 g Spätzle\n250 g Bergkäse\n3 Zwiebel(n)\n30 g Butter\n1 Bund Schnittlauch",
    ),
    # extra themes, no day of their own
    (
        "Chili con Carne",
        ["Fleisch", "Hülsenfrüchte", MAIN, KID],
        "4",
        "500 g Rinderhack\n2 Zwiebel(n)\n1 Dose Kidneybohnen\n1 Dose Mais\n2 Dose stückige Tomaten\n1 Paprika",
    ),
    (
        "Ofengemüse mit Feta",
        ["Vegetarisch", MAIN],
        "4",
        "1 kg Kartoffeln\n2 Paprika\n1 Zucchini\n2 rote Zwiebel(n)\n200 g Feta\n3 EL Olivenöl",
    ),
    # Neu: candidates for the Neu-Slot
    (
        "Kürbissuppe mit Ingwer",
        [MAIN, "Neu"],
        "4",
        "1 Hokkaido-Kürbis\n1 Zwiebel(n)\n1 Stück Ingwer\n200 ml Sahne\n800 ml Gemüsebrühe",
    ),
    (
        "Gefüllte Paprika mit Couscous",
        [MAIN, "Neu"],
        "4",
        "4 Paprika\n200 g Couscous\n200 g Feta\n1 Zucchini\n1 Dose stückige Tomaten",
    ),
    (
        "Quark-Gnocchi mit Salbeibutter",
        ["Eier/Quark", MAIN, "Neu"],
        "4",
        "500 g Magerquark\n2 Ei(er)\n200 g Mehl\n80 g Parmesan\n60 g Butter\n1 Bund Salbei",
    ),
    (
        "Rote-Bete-Risotto mit Ziegenkäse",
        ["Pasta/Reis", MAIN, "Neu"],
        "4",
        "300 g Risottoreis\n500 g gekochte Rote Bete\n100 g Ziegenfrischkäse\n1 Zwiebel(n)\n1 l Gemüsebrühe",
    ),
    # no theme yet: shows up as a recipe to sort in
    (
        "Flammkuchen",
        [MAIN],
        "2",
        "1 Flammkuchenteig\n200 g Schmand\n150 g Speckwürfel\n2 Zwiebel(n)",
    ),
]

VERDICTS = ["gut", "gut", "mittel", "gut", "schlecht", "gut", "mittel"]
PEOPLE = ["Anna", "Ben"]


def lunches(plan):
    return [m for m in plan.meals if m.recipe_uid and not m.skipped and not m.leftovers]


def rate_week(svc: Tischlein, plan, today: date, offset: int, new_dish: bool = True) -> None:
    """A rating for every eaten lunch up to today; the Neu dish a "gut" (so it joins the rotation),
    or with `new_dish=False` none, so its Rückmeldung is still open."""
    for n, m in enumerate(lunches(plan)):
        if m.day >= today:
            continue
        r = svc.store.recipe(m.recipe_uid)
        is_new = bool(r and r.has_tag("Neu"))
        if is_new and not new_dish:
            continue
        verdict = "gut" if is_new else VERDICTS[(n + offset) % len(VERDICTS)]
        svc.rate(m.recipe_uid, m.day, verdict, PEOPLE[(n + offset) % len(PEOPLE)])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("ziel", type=Path, help="Ordner für die Demo-Datenbank, z. B. data-demo")
    ap.add_argument("--fotos", type=Path, help="Ordner mit frei lizenzierten Fotos (.jpg)")
    args = ap.parse_args()
    args.ziel.mkdir(parents=True, exist_ok=True)
    db = args.ziel / "tischlein.db"
    if db.exists():
        db.unlink()
    photos = sorted(args.fotos.glob("*.jpg"))[: len(RECIPES)] if args.fotos else []
    (args.ziel / "bilder").mkdir(exist_ok=True)

    raws = []
    for n, (name, cats, servings, ingredients) in enumerate(RECIPES, start=1):
        raw = {
            "uid": f"DEMO{n}",
            "name": name,
            "categories": cats,
            "servings": servings,
            "rating": 5 if KID in cats else 4,
            "ingredients": ingredients,
            "directions": "Zutaten vorbereiten, kochen, abschmecken und warm servieren.",
            "hash": f"demo{n}",
        }
        if n <= len(photos):
            raw["photo_hash"] = f"demofoto{n:08d}"
            shutil.copy(photos[n - 1], args.ziel / "bilder" / f"DEMO{n}-{raw['photo_hash'][:16]}.jpg")
        raws.append(raw)

    svc = Tischlein(Store(str(db)), load_config(Path("tischlein.toml")), rng=random.Random(4))
    svc.store.replace_recipes([recipe_from_json(r) for r in raws])
    svc.store.replace_paprika_cache({r["uid"]: (r["hash"], r) for r in raws})

    today = date.today()
    this_week = week_start_of(today)
    two_back, last_week, next_week = (this_week + timedelta(weeks=k) for k in (-2, -1, 1))

    # two weeks back: approved and rated; on Friday the family ate out instead (Nachtrag)
    plan = svc.generate(two_back, today=two_back)
    svc.set_status(two_back, "freigegeben", notify=False)
    svc.log_cooked(two_back + timedelta(days=4), name="Pizza beim Italiener", person="Anna", today=today)
    rate_week(svc, svc.eaten(plan), today, 0)  # as eaten: nobody rates the dish the pizza replaced

    # last week: Tuesday without lunch, the rest approved and rated
    svc.generate(last_week, today=last_week)
    svc.set_day_free(last_week + timedelta(days=1), "Kita / Schule")
    plan = svc.set_status(last_week, "freigegeben", notify=False)
    rate_week(svc, plan, today, 3)

    # this week: Monday's dish lasts until Tuesday; on Wednesday a dish chosen by hand, with a comma
    # in its name (the list shows its day all the same), for six; a list half done
    svc.generate(this_week, today=this_week)
    svc.set_leftovers(this_week, True)
    wednesday = this_week + timedelta(days=2)
    comma = next(r for r in svc.store.recipes() if r.name.startswith("Seelachs, "))
    svc.choose(wednesday, comma.uid, today=this_week)
    svc.set_servings(wednesday, 6)
    plan = svc.set_status(this_week, "freigegeben", notify=False)
    rate_week(svc, plan, today, 5, new_dish=False)
    svc.generate_shopping(this_week)
    svc.store.add_shopping_item(this_week, "Kaffee", "500 g")
    items = svc.store.shopping(this_week)
    for i in items[1:6:2]:
        svc.set_item_done(i["id"], True, "Ben")

    # next week: a draft that waits for approval
    svc.generate(next_week, today=today)

    print(
        f"Demo in {args.ziel}: {len(raws)} Rezepte, {len(photos)} Fotos, "
        f"Wochen ab {two_back:%d.%m.} bis {next_week:%d.%m.} (nächste als Entwurf)"
    )


if __name__ == "__main__":
    main()
