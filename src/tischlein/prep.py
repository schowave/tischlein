"""Preparation from a recipe's ingredients and directions, with the day it is due (rules, no LLM)."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class PrepTask:
    key: str  # names the task of a day: ticked off in Tischlein or from the notification
    text: str
    days_before: int = 1  # 0 = in the morning of the day itself


MAX_DAYS = 5  # nothing is prepared longer ahead than this

_FROZEN = re.compile(r"\b(TK|tiefgek[üu]hlt|gefroren|Tiefk[üu]hl)", re.I)
_BIG = re.compile(r"\w*(braten|keule|haxe)\b|\b(Gans|Pute|Ente)\b|\bganze\w* (Hähnchen|Huhn|Ente|Pute)", re.I)
_DAYS = re.compile(
    r"\b(\d)(?:\s*(?:-|–|bis)\s*(\d))?\s*Tage\b[^.\n]{0,60}?\b(marinier|einleg|beiz|zieh)"
    r"|\b(?:marinier|einleg|beiz|zieh)\w*[^.\n]{0,60}?\b(\d)(?:\s*(?:-|–|bis)\s*(\d))?\s*Tage\b",
    re.I,
)
_MARINADE = re.compile(r"\bmarinier|\bMarinade\b", re.I)
_YEAST = re.compile(r"\bHefe\b", re.I)
_STALE = re.compile(r"\bvom Vortag\b|\baltbacken\b|\bKnödelbrot\b", re.I)
_DRIED = re.compile(
    r"\b(getrocknet|trocken)\w*\b[^;]*\b(Kichererbsen|Bohnen)\b|\b(Kichererbsen|Bohnen)\b[^;]*\bgetrocknet", re.I
)


def _long_marinade(directions: str) -> int:
    """'3 Tage in der Marinade ziehen lassen' -> 3; 0 when it does not take days."""
    m = _DAYS.search(directions)
    days = max((int(g) for g in m.groups() if g and g.isdigit()), default=0) if m else 0
    return min(days, MAX_DAYS)


def prep_tasks(ingredients: str, directions: str = "") -> list[PrepTask]:
    """Things to do ahead so lunch works out, the ones due first in front."""
    text = f"{ingredients}\n{directions}"
    tasks = []
    if any(_FROZEN.search(line) and _BIG.search(line) for line in ingredients.splitlines()):
        tasks.append(
            PrepTask("auftauen-gross", "Großes Stück aus dem Tiefkühler in den Kühlschrank legen (braucht 2 Tage)", 2)
        )
    elif _FROZEN.search(text):
        tasks.append(PrepTask("auftauen", "Tiefkühlware am Vorabend in den Kühlschrank legen"))
    if days := _long_marinade(directions):
        tasks.append(PrepTask("einlegen", f"Einlegen bzw. marinieren (braucht {days} Tage)", days))
    elif _MARINADE.search(text):
        tasks.append(PrepTask("marinieren", "Am Vorabend marinieren"))
    if _YEAST.search(text):
        tasks.append(PrepTask("hefeteig", "Hefeteig braucht Zeit zum Gehen, rechtzeitig ansetzen", 0))
    if _STALE.search(text):
        tasks.append(PrepTask("altbacken", "Altbackenes Brot bzw. Brötchen bereitlegen"))
    if _DRIED.search(ingredients):
        tasks.append(PrepTask("einweichen", "Getrocknete Hülsenfrüchte über Nacht einweichen"))
    return sorted(tasks, key=lambda t: -t.days_before)


def prep_hints(ingredients: str, directions: str = "") -> list[str]:
    return [t.text for t in prep_tasks(ingredients, directions)]


def shows_on(task: PrepTask, days_ahead: int) -> bool:
    """Does the task belong on the page `days_ahead` days before its dish? The day before shows
    everything (also what is due next morning), earlier days what already has to start."""
    if days_ahead == 0:
        return task.days_before == 0
    return days_ahead == 1 or task.days_before >= days_ahead
