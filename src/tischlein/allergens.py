"""Allergies: which recipes name an ingredient someone must not eat. Pure rules, no I/O.

Unlike a dislike (ingredients.naming) this errs on the side of leaving out too much: a word counts
anywhere inside another one, and the common allergens stand for the foods that contain them. It reads
only ingredient names, so it cannot know traces or what is in a ready-made product.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

_FLOUR = (
    "mehl nudel pasta spaghetti penne fusilli tagliatelle lasagne makkaroni spätzle gnocchi brot brötchen toast "
    "rigatoni farfalle linguine tortellini tortelloni ravioli maultasche conchiglie orecchiette orzo cannelloni "
    "pappardelle fettuccine bucatini tortiglioni bandnudel capellini baguette ciabatta croissant brezel zwieback "
    "panko crouton sojasauce sojasosse keks kuchen biskuit filoteig yufka pita"
)
_NUTS = "nuss mandel cashew pistazie marzipan nougat nutella"
_DAIRY = (
    "milch sahne butter käse quark joghurt jogurt schmand rahm fraîche fraiche feta mozzarella parmesan ricotta "
    "mascarpone skyr molke gouda emmentaler halloumi gorgonzola camembert "
    "cheddar pecorino gruyere edamer brie burrata grana manchego raclette tilsiter roquefort creme obers topfen "
    "kefir ayran ghee"
)

# allergen -> (what the family may type, parts of words that contain it, words that look like it but do not)
_GROUPS: tuple[tuple[str, str, str], ...] = (
    ("erdnuss erdnüsse", "erdnuss", ""),
    (
        "nuss nüsse schalenfrüchte",
        _NUTS,
        "muskatnuss kokosnuss genuss butternuss walnussgroß",
    ),  # "Nüsse" may well mean peanuts too
    (
        "milch laktose milchprodukte kuhmilch milcheiweiß",
        _DAIRY,
        "kokosmilch hafermilch mandelmilch sojamilch reismilch erdnussbutter kakaobutter mandelbutter "
        "leberkäse butternut abrieb",
    ),
    (
        "gluten weizen getreide",
        _FLOUR + " weizen dinkel roggen gerste couscous bulgur grieß paniermehl semmel knödel tortilla wrap seitan"
        " blätterteig pizzateig hefeteig strudelteig fischstäbchen",
        "mehlig maismehl reismehl mandelmehl kichererbsenmehl kartoffelmehl reisnudel glasnudel johannisbrotkernmehl",
    ),
    (
        "ei eier hühnerei hühnereier",
        "ei eier hühnerei eigelb eiweiß eiklar mayonnaise mayo pfannkuchen",
        "mayoran eiertomaten",
    ),
    (
        "fisch",
        "fisch lachs thunfisch kabeljau seelachs forelle hering makrele sardelle sardine anchovi dorade zander "
        "rotbarsch pangasius scholle matjes dorsch barsch karpfen heilbutt steinbutt saibling wels surimi kaviar",
        "tintenfisch",
    ),
    (
        "krebstiere krustentiere garnelen meeresfrüchte",
        "garnele shrimp krabbe krebs hummer scampi langust meeresfrücht",
        "",
    ),
    ("weichtiere muscheln", "muschel tintenfisch calamari oktopus austern meeresfrücht", ""),
    ("soja", "soja tofu edamame miso tempeh", ""),
    ("sesam", "sesam tahin tahini", ""),
    ("sellerie", "sellerie", ""),
    ("senf", "senf", ""),
    ("lupine lupinen", "lupine", ""),
)


def _fold(text: str) -> str:
    """Lower case without umlauts, so "Walnüsse" also finds "Walnuss"."""
    return text.casefold().translate(str.maketrans("äöüîèéêâ", "aouieeea"))


def _parts(word: str) -> tuple[list[str], list[str]]:
    """(parts of words that mean `word`, look-alikes that do not)."""
    w = _fold(word.strip())
    for names, contains, but in _GROUPS:
        if w in _fold(names).split():
            exact = [] if len(w) <= 3 else [w]
            return [*_fold(contains).split(), *exact], _fold(but).split()
    stem = w[:-1] if len(w) > 4 and w.endswith(("n", "e", "s")) else w
    return [stem], []


def _names(token: str, word: str) -> bool:
    parts, but = _parts(word)
    for b in but:
        token = token.replace(b, " ")
    if any(len(p) > 3 and p in token for p in parts) or any(len(p) <= 3 and p == token for p in parts):
        return True
    return _fold(word.strip()) == token


def containing(words: Iterable[str], index: Mapping[str, Iterable[str]]) -> dict[str, frozenset[str]]:
    """Per recipe the allergies in `words` that its texts name. The texts are whole ingredient lines
    (also what stands in brackets) and the recipe's name, not the shortened ingredient names."""
    words = [w.strip() for w in words if w.strip()]
    out = {}
    for uid, names in index.items() if words else ():
        tokens = {t for n in names for t in re.findall(r"[^\W\d_]+", _fold(n))}
        # several words ("rote bete") are looked up as they stand
        found = {
            w
            for w in words
            if any(_names(t, w) for t in tokens) or (" " in w and any(_fold(w) in _fold(n) for n in names))
        }
        if found:
            out[uid] = frozenset(found)
    return out
