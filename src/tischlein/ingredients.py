"""Find recipes by the ingredients they name. Pure rules on the ingredient index {uid: [names]}."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

from . import shopping


def _tokens(name: str) -> set[str]:
    return set(re.findall(r"[^\W\d_]+", name.casefold()))  # casefold: "ß" is "ss" here and in _forms


def _forms(word: str) -> tuple[set[str], bool]:
    """(spellings of the word, does it also count as the end of a compound?)"""
    w = word.casefold()
    if len(w) <= 3:  # "Ei": only "ei" and "eier", never "ein" or "eis"
        return {w, w + "er"}, False
    # "Reis" keeps its s: the stem "rei" would find "Kartoffelbrei" and "glutenfrei"
    stem = w[:-1] if len(w) > 4 and w.endswith(("n", "e", "s")) else w
    return {w, stem, stem + "n", stem + "en", stem + "e", stem + "s", stem + "er"}, True


# Foods of their own that end like another one: "Lauch" is not "Knoblauch". They match only as themselves.
# ("Knoblauchbutter" is butter all the same: only the food itself is meant, in the singular or plural.)
_OWN_FOODS = (
    r"(?:knoblauch|schnittlauch|bärlauch|kichererbse|süsskartoffel|kokosmilch|mandelmilch|hafermilch|sojamilch|"
    r"erdnussbutter|kakaobutter|muskatnuss|kokosnuss)"
)
_OWN = re.compile(rf"^{_OWN_FOODS}(?:n|en|e|s)?$")


def naming(words: Iterable[str], index: Mapping[str, list[str]]) -> dict[str, frozenset[str]]:
    """Per recipe the `words` its ingredients name (only recipes that name any). A word matches as
    itself, in a plural form or as the end of a compound ("Pilze" finds "Steinpilze"), never as its
    start: "Oliven" does not find "Olivenöl", and short words like "Ei" match only themselves. A word
    of several parts ("Rote Bete") needs all of them."""
    parts = {w: [_forms(p) for p in re.findall(r"\w+", w)] for w in words if w.strip()}
    out = {}
    for uid, names in index.items():
        found = set()
        for name in names:
            tokens = _tokens(name)
            for w, forms in parts.items():
                if forms and all(
                    any(t in f or (compound and not _OWN.match(t) and any(t.endswith(x) for x in f)) for t in tokens)
                    for f, compound in forms
                ):
                    found.add(w)
        if found:
            out[uid] = frozenset(found)
    return out


def mentions(query: str, text: str) -> bool:
    """Does the text contain every word of a search, also as part of a longer one ("Kürbis" in
    "Kürbiscurry")? A food of its own does not count: "Lauch" is not in "Knoblauchbrösel"."""
    text = text.casefold()
    plain = re.sub(_OWN_FOODS, " ", text)
    words = re.findall(r"\w+", query.casefold())
    return bool(words) and all(w in (text if re.search(_OWN_FOODS, w) else plain) for w in words)


# What is sold in a pack larger than a dish often needs and does not keep once opened:
# (name shown, pattern, usual pack in g/ml or None when it is sold by the piece). First match wins.
_PACKS: tuple[tuple[str, re.Pattern, int | None], ...] = tuple(
    (name, re.compile(pattern, re.I), size)
    for name, pattern, size in (
        ("Saure Sahne", r"\bsaure\w* sahne\b|\bsauerrahm\b", 200),
        ("Crème fraîche", r"\bcr[eè]me fra[iî]che\b", 200),
        ("Kokosmilch", r"\bkokosmilch\b", 400),
        ("Buttermilch", r"\bbuttermilch\b", 500),
        ("Schmand", r"\bschmand\b", 200),
        ("Sahne", r"\b\w*sahne\b", 200),
        ("Frischkäse", r"\b\w*frischkäse\b", 200),
        ("Mascarpone", r"\bmascarpone\b", 250),
        ("Ricotta", r"\bricotta\b", 250),
        ("Mozzarella", r"\bmozzarella\b", 125),
        ("Feta", r"\b(feta|schafskäse|hirtenkäse)\b", 200),
        ("Lauch", r"\b(lauch|porree)\b", None),
        ("Sellerie", r"\b\w*sellerie\b", None),
        ("Weißkohl", r"\b(wei(ß|ss)kohl|spitzkohl)\b", None),
        ("Chinakohl", r"\bchinakohl\b", None),
        ("Rotkohl", r"\brotkohl\b", None),
        ("Kürbis", r"\b(\w*kürbis|hokkaido|butternut)\b", None),
        ("Petersilie", r"\bpetersilie\b", None),
        ("Koriander", r"\bkoriander(grün)?\b", None),
        ("Dill", r"\bdill\b", None),
        ("Basilikum", r"\bbasilikum\b", None),
    )
)
_KEEPS = re.compile(r"\b(tk|tiefkühl\w*|getrocknet\w*|gemahlen\w*|pulver|samen|salz|gerebelt\w*)\b", re.I)
_SPOONS = {"el", "tl", "esslöffel", "teelöffel", "prise", "schuss", "spritzer"}


def opened_packs(ingredients: str, factor: float = 1.0) -> frozenset[str]:
    """Perishables of which the recipe, scaled by `factor`, leaves a part of the pack over."""
    out = set()
    for line in shopping.ingredient_lines(ingredients):
        if _KEEPS.search(line):
            continue
        p = shopping.parse_line(line)
        hit = next(((name, size) for name, pattern, size in _PACKS if pattern.search(p["name"])), None)
        if hit is None or p["qty"] is None:
            continue
        name, size = hit
        qty, unit = p["qty"] * factor, p["unit"].casefold()
        if unit in ("g", "ml"):
            used = (qty / size) % 1 if size else 0.0  # by the piece, but weighed: how much is left is unknown
        elif unit in _SPOONS:
            used = 0.1
        else:
            used = qty % 1
        if 0.02 < used < 0.9:  # a last tenth is no leftover worth planning for
            out.add(name)
    return frozenset(out)
