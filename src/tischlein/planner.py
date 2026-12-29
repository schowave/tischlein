"""Rotation planner. Pure functions: all state comes in as arguments."""

from __future__ import annotations

import random
import re
from collections.abc import Iterable, Mapping
from datetime import date, timedelta

from .config import DayRule, PlanConfig
from .models import Meal, Recipe, Verdict

SAFE_HINT = "Neu-Slot: sichere Komponente dazu servieren (z. B. Nudeln, Brot, Gurke)."
QUICK_MINUTES = 30
QUICK_TAG = "Schnell"
AVOID_REASON = "Enthält etwas, das die Kinder nicht mögen; nichts anderes zum Thema übrig"
QUICK_REASON = "Kein schnelles Rezept zum Thema"
ANY_THEME = "Beliebig"  # Themenwechsel to "any lunch dish"
USE_UP = 6.0  # chance factor for a dish with something from the "Muss weg" list
SHARED_PACK = 2.0  # ... for one that finishes a pack another dish of the week leaves open


def _hours(part: str) -> float:
    """'1', '1.5', '1 1/2', '1½', '1 ½', '½' -> hours."""
    total = 0.0
    for p in re.findall(r"\d+/\d+|\d+(?:\.\d+)?|½|¼|¾", part):
        total += {"½": 0.5, "¼": 0.25, "¾": 0.75}.get(p) or (
            int(p.split("/")[0]) / int(p.split("/")[1]) if "/" in p else float(p)
        )
    return total


def minutes(text: str) -> int | None:
    """Paprika's free-text time in minutes: "25 Min.", "1 Std. 15 Min.", "1:30", "1h30", "1½ Std.",
    "1 1/2 Std."; several parts ("10 Min. + 20 Min. Backzeit") are added up."""
    t = (text or "").casefold().replace(",", ".")
    if m := re.fullmatch(r"\s*(\d+):(\d{2})\s*", t):
        return int(m.group(1)) * 60 + int(m.group(2))
    if m := re.fullmatch(r"\s*(\d+)\s*h\s*(\d+)\s*(?:min\.?)?\s*", t):  # "1h30"
        return int(m.group(1)) * 60 + int(m.group(2))
    num = r"(?:\d+(?:\.\d+)?(?:\s*(?:\d/\d|[½¼¾]))?|\d/\d|[½¼¾])"
    hours = re.findall(rf"({num})\s*(?:std|stunde|h(?![a-z])|hour|hr)", t)
    mins = re.findall(r"(\d+)\s*(?:min|m(?![a-z]))", t)
    if not hours and not mins:
        return None
    return int(sum(_hours(h) for h in hours) * 60 + sum(int(m) for m in mins))


def is_quick(r: Recipe) -> bool:
    n = minutes(r.total_time)
    return r.has_tag(QUICK_TAG) or (n is not None and n <= QUICK_MINUTES)


def is_lunch(r: Recipe, config: PlanConfig) -> bool:
    """Main dishes and anything with a protein theme; keeps bread and cake out of the new slot."""
    return r.has_tag(config.main_tag) or any(r.has_tag(t) for t in config.themes)


def _prefer(pool: list[Recipe], keep, reason: str) -> tuple[list[Recipe], str]:
    """The part of the pool that passes `keep`, or the whole pool with a reason when none does."""
    preferred = [r for r in pool if keep(r)]
    return (preferred, "") if preferred else (pool, reason if pool else "")


def week_start_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


class _View:
    """Recipes as the planner sees them: Paprika tags overlaid with local feedback."""

    def __init__(
        self,
        recipes: Iterable[Recipe],
        config: PlanConfig,
        feedback: Mapping[str, Verdict],
        forbidden: frozenset[str] = frozenset(),
    ):
        self.config = config
        self.feedback = feedback
        self.recipes = [r for r in recipes if feedback.get(r.uid) != "nein" and r.uid not in forbidden]

    def kid_ok(self, r: Recipe) -> bool:
        return self.feedback.get(r.uid) == "ok" or r.has_tag(self.config.kid_tag)

    def is_new(self, r: Recipe) -> bool:
        return r.uid not in self.feedback and r.has_tag(self.config.new_tag)

    def is_lunch(self, r: Recipe) -> bool:
        return is_lunch(r, self.config)

    def with_theme(self, theme: str) -> list[Recipe]:
        if theme == ANY_THEME:
            return [r for r in self.recipes if self.is_lunch(r)]
        return [r for r in self.recipes if r.has_tag(theme)]


def _pick(
    candidates: list[Recipe],
    day: date,
    taken: set[str],
    last_cooked: Mapping[str, date],
    cooldown_weeks: int,
    rng: random.Random,
    weights: Mapping[str, float] | None = None,
) -> tuple[Recipe | None, str]:
    pool = [r for r in candidates if r.uid not in taken]
    if not pool:
        return None, ""
    cutoff = day - timedelta(weeks=cooldown_weeks)
    fresh = [r for r in pool if last_cooked.get(r.uid, date.min) <= cutoff]
    if fresh:
        factors = weights or {}
        w = [(r.rating + 1) * factors.get(r.uid, 1.0) for r in fresh]
        return rng.choices(fresh, weights=w, k=1)[0], ""
    oldest = min(pool, key=lambda r: (last_cooked.get(r.uid, date.min), r.name))
    return oldest, "Cooldown gelockert: zu wenige Rezepte für dieses Thema"


def plan_day(
    day: date,
    rule: DayRule,
    view: _View,
    taken: set[str],
    last_cooked: Mapping[str, date],
    rng: random.Random,
    weights: Mapping[str, float] | None = None,
    avoid: set[str] = frozenset(),
    quick: bool = False,
    new_slot: bool = True,
) -> Meal:
    cfg = view.config
    themed = view.with_theme(rule.theme)

    if new_slot and cfg.new_slot == rule.weekday:
        new = [r for r in view.recipes if view.is_new(r) and view.is_lunch(r)]
        new = [r for r in new if r.uid not in avoid]
        if quick:  # a quick day keeps the new slot only for a quick new dish
            new = [r for r in new if is_quick(r)]
        new_themed = [r for r in new if r in themed]
        for pool in (new_themed, new):
            recipe, _ = _pick(pool, day, taken, last_cooked, 0, rng, weights)
            if recipe:
                return Meal(day, recipe.uid, recipe.name, rule.theme, is_new=True, reason=SAFE_HINT)

    # dishes already planned this week are out first: a taken dish must not count as the alternative
    regular = [r for r in themed if not view.is_new(r) and r.uid not in taken]
    kid_ok = [r for r in regular if view.kid_ok(r)]
    reason = ""
    pool = kid_ok
    if not kid_ok:
        pool = regular
        reason = f"Kein {cfg.kid_tag}-Rezept zum Thema {rule.theme}"
    pool, avoid_reason = _prefer(pool, lambda r: r.uid not in avoid, AVOID_REASON)
    quick_reason = ""
    if quick:
        pool, quick_reason = _prefer(pool, is_quick, QUICK_REASON)
    recipe, pick_reason = _pick(pool, day, taken, last_cooked, cfg.cooldown_weeks, rng, weights)
    if recipe is None:
        return Meal(
            day,
            None,
            f"Freie Wahl ({rule.theme})",
            rule.theme,
            reason=f"Kein Rezept mit Kategorie „{rule.theme}“ gefunden",
        )
    reasons = (reason, avoid_reason, quick_reason, pick_reason)
    return Meal(day, recipe.uid, recipe.name, rule.theme, reason="; ".join(x for x in reasons if x))


def _boosted(
    weights: Mapping[str, float],
    in_week: Mapping[str, date],
    use_up: Mapping[str, frozenset[str]],
    packs: Mapping[str, frozenset[str]],
    use_up_since: Mapping[str, date],
) -> dict[str, float]:
    """The weights for the next day: dishes that use what must go (until a dish of the week does,
    on or after the day it was entered: what an earlier dish left over still must go) or
    that finish a pack another dish of the week opens come more often."""
    done = {w for uid, d in in_week.items() for w in use_up.get(uid, ()) if d >= use_up_since.get(w, date.min)}
    opened = {p for uid in in_week for p in packs.get(uid, ())}
    out = dict(weights)
    for uid, words in use_up.items():
        if words - done:
            out[uid] = out.get(uid, 1.0) * USE_UP
    for uid, names in packs.items():
        if names & opened:
            out[uid] = out.get(uid, 1.0) * SHARED_PACK
    return out


def plan_week(
    week_start: date,
    recipes: Iterable[Recipe],
    config: PlanConfig,
    last_cooked: Mapping[str, date] | None = None,
    feedback: Mapping[str, Verdict] | None = None,
    rng: random.Random | None = None,
    keep: Mapping[date, Meal] | None = None,
    exclude: Iterable[str] = (),
    skip: Mapping[date, str] | None = None,
    weights: Mapping[str, float] | None = None,
    avoid: Iterable[str] = (),
    quick: Iterable[date] = (),
    themes: Mapping[date, str] | None = None,
    forbidden: Iterable[str] = (),
    use_up: Mapping[str, frozenset[str]] | None = None,
    packs: Mapping[str, frozenset[str]] | None = None,
    use_up_since: Mapping[str, date] | None = None,
) -> list[Meal]:
    """Plan lunches for the week starting on week_start (a Monday).

    Meals in `keep` stay as they are; only the other days are (re)planned.
    Recipes in `exclude` are not picked (used when swapping a single day).
    Days in `skip` (date -> reason) get no lunch. `weights` multiplies a recipe's chance
    (from the family's ratings; 1.0 = neutral). Recipes in `avoid` (an ingredient the children
    don't like) are only picked when nothing else fits; on `quick` days dishes up to 30 minutes
    (or tagged "Schnell") come first. `themes` (date -> theme) replaces the weekly theme of a day
    (Themenwechsel; ANY_THEME = any lunch dish). A new dish already kept (picked by hand) fills the
    week's new slot: the slot day then gets a regular dish.

    Recipes in `forbidden` (an allergy) are never picked, not even when nothing else is left.
    `use_up` (uid -> what must go that the recipe needs; `use_up_since`: when each was entered) and
    `packs` (uid -> perishables it leaves an open pack of) raise a recipe's chance, see _boosted.
    Kept meals on days outside the weekly schedule (it changed meanwhile) stay in the week.
    """
    if week_start.weekday() != 0:
        raise ValueError("week_start muss ein Montag sein")
    last_cooked = last_cooked or {}
    keep = keep or {}
    rng = rng or random.Random()
    view = _View(recipes, config, feedback or {}, frozenset(forbidden))
    avoid, quick = set(avoid), set(quick)

    in_week = {m.recipe_uid: m.day for m in keep.values() if m.recipe_uid and not m.leftovers}
    taken = {m.recipe_uid for m in keep.values() if m.recipe_uid} | set(exclude)
    new_open = not any(m.is_new for m in keep.values())
    meals: list[Meal] = []
    for rule in config.days:
        day = week_start + timedelta(days=rule.weekday)
        if themes and day in themes:
            rule = DayRule(rule.weekday, themes[day])
        if skip and day in skip:
            meal = Meal(day, None, "Kein Mittagessen", rule.theme, reason=skip[day], skipped=True)
        else:
            meal = keep.get(day) or plan_day(
                day,
                rule,
                view,
                taken,
                last_cooked,
                rng,
                _boosted(weights or {}, in_week, use_up or {}, packs or {}, use_up_since or {}),
                avoid=avoid,
                quick=day in quick,
                new_slot=new_open,
            )
        if meal.recipe_uid:
            taken.add(meal.recipe_uid)
            in_week.setdefault(meal.recipe_uid, day)
        meals.append(meal)
    planned = {m.day for m in meals}
    meals += [m for d, m in keep.items() if d not in planned]
    return sorted(meals, key=lambda m: m.day)
