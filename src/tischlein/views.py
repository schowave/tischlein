"""View models for the web UI: everything the templates show, computed from the service."""

from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path

from . import changelog, season, shopping, webrecipe
from .config import WEEKDAY_NAMES, WEEKDAYS
from .models import Meal, Recipe, WeekPlan, with_cooked
from .planner import is_lunch, week_start_of
from .service import Tischlein

MONTHS = [
    "Januar",
    "Februar",
    "März",
    "April",
    "Mai",
    "Juni",
    "Juli",
    "August",
    "September",
    "Oktober",
    "November",
    "Dezember",
]


# one wording for a rating everywhere: buttons, week, Rückblick
VERDICT_LABELS = {"gut": "Gut", "mittel": "Ging so", "schlecht": "Kam nicht an", "nie": "Nie wieder"}


def long_date(d: date) -> str:
    return f"{WEEKDAY_NAMES[d.weekday()]}, {d.day}. {MONTHS[d.month - 1]}"


def span(start: date, end: date) -> str:
    if start.month == end.month:
        return f"{start.day}.–{end.day}. {MONTHS[end.month - 1]}"
    return f"{start.day}. {MONTHS[start.month - 1]} – {end.day}. {MONTHS[end.month - 1]}"


def week_span(start: date, plan: WeekPlan | None) -> str:
    """Monday to Friday, or longer when the plan has a weekend day."""
    days = [m.day for m in plan.meals if m.recipe_uid or m.skipped] if plan else []
    return span(start, max([start + timedelta(days=4), *days]))


def is_kid_ok(svc: Tischlein, r: Recipe | None, feedback: dict) -> bool:
    if r is None:
        return False
    return r.has_tag(svc.config.kid_tag) or feedback.get(r.uid) == "ok"


def recipe_json(svc: Tischlein, r: Recipe, feedback: dict, wishes: set[str] | None = None) -> dict:
    wishes = set(svc.store.wishes()) if wishes is None else wishes
    themes = [t for t in svc.config.themes if r.has_tag(t)]
    return {
        "uid": r.uid,
        "name": r.name,
        "tags": list(r.tags),
        "rating": r.rating,
        "kinder_ok": is_kid_ok(svc, r, feedback),
        "kinder_tag": r.has_tag(svc.config.kid_tag),
        "themen": themes,
        "hauptspeise": r.has_tag(svc.config.main_tag),
        "rueckmeldung": feedback.get(r.uid),
        "bild": r.uid in svc_photos(svc),
        "saison": svc.season_of(date.today().month).get(r.uid, ([], []))[0],
        "gewuenscht": r.uid in wishes,
    }


def svc_photos(svc: Tischlein) -> set[str]:
    """UIDs whose raw Paprika data has a photo (cached per request on the service)."""
    cache = getattr(svc, "_photo_uids", None)
    if cache is None or cache[0] != svc.store.meta("last_sync"):
        uids = {uid for uid, (_, raw) in svc.store.paprika_cache().items() if raw.get("photo_hash") or raw.get("photo")}
        cache = (svc.store.meta("last_sync"), uids)
        svc._photo_uids = cache
    return cache[1] | svc.web_photo_uids()  # Web-Rezepte keep their photo locally


def _hero(svc: Tischlein, plans: dict, today: date, recipes: dict, feedback: dict) -> dict:
    """The dish the family asks about first: today's, or the next one planned, plus what to prepare.

    Meals with a recipe count even on a skip day, as in the week grid and day_info; free days are
    meals marked skipped. Preparation is what is due today, whichever dish it is for (prep_due).
    """
    upcoming = sorted(
        ((m, p) for p in plans.values() if p for m in p.meals if m.recipe_uid and not m.skipped and m.day >= today),
        key=lambda mp: mp[0].day,
    )
    if not upcoming:
        return {"meal": None, "headline": "Mahlzeit. Gerade ist nichts geplant.", "prep": [], "photo": False}
    meal, plan = upcoming[0]
    tomorrow = today + timedelta(days=1)
    if meal.day == today:
        headline = f"Heute gibt’s {meal.name}."
    elif meal.day == tomorrow:
        headline = f"Morgen gibt’s {meal.name}."
    elif (meal.day - today).days < 7:
        headline = f"{WEEKDAY_NAMES[meal.day.weekday()]} gibt’s {meal.name}."
    else:
        headline = f"Am {long_date(meal.day)} gibt’s {meal.name}."
    groups: list[dict] = []
    for t in svc.prep_due(today):
        if not groups or groups[-1]["day"] != t["day"]:
            ahead = (t["day"] - today).days
            when = {0: "heute Mittag", 1: "morgen"}.get(ahead, WEEKDAY_NAMES[t["day"].weekday()])
            groups.append(
                {"day": t["day"], "when": when, "dish": t["dish"] if t["day"] != meal.day else "", "tasks": []}
            )
        groups[-1]["tasks"].append(t)
    raw = svc.store.raw_recipe(meal.recipe_uid)
    return {
        "meal": meal,
        "headline": headline,
        "date": long_date(meal.day),
        "draft": plan.status != "freigegeben",
        "prep": groups,
        "photo": meal.recipe_uid in svc_photos(svc),
        "kid_ok": is_kid_ok(svc, recipes.get(meal.recipe_uid), feedback),
        "time": ((raw[1] if raw else {}).get("total_time") or "").strip(),
    }


def cook_view(svc: Tischlein, day: date, today: date | None = None) -> dict:
    """The dish of `day` for cooking: ingredients scaled to the planned portions, steps, photo."""
    today = today or date.today()
    plan = svc.eaten_plan(week_start_of(day))
    meal = next((m for m in plan.meals if m.day == day and m.recipe_uid and not m.skipped), None) if plan else None
    if meal is None:
        raise KeyError(f"Am {day:%d.%m.} ist kein Gericht geplant.")
    entry = svc.store.raw_recipe(meal.recipe_uid)
    raw = entry[1] if entry else {}
    p = svc.week_servings(week_start_of(day)).get(day) or {"base": svc.config.portions, "servings": svc.config.portions}
    factor = p["servings"] / p["base"]
    ingredients = [
        {"text": line if head else shopping.scale_line(line, factor), "head": head}
        for line, head in shopping.ingredient_entries(raw.get("ingredients") or "")
    ]
    steps = [s.strip() for s in re.split(r"\n\s*\n|\n(?=\d+[.)]\s)", raw.get("directions") or "") if s.strip()]
    if len(steps) == 1:
        steps = [s.strip() for s in steps[0].splitlines() if s.strip()]
    return {
        "meal": meal,
        "date": long_date(day),
        "servings": p["servings"],
        "base": p["base"],
        "scaled": abs(factor - 1) > 1e-9,
        "ingredients": ingredients,
        "steps": steps,
        "time": (raw.get("total_time") or "").strip(),
        "photo": meal.recipe_uid in svc_photos(svc),
        "prep": svc.day_info(day).get("vorbereitung", []),
        "allergy": svc.allergies_in(meal.recipe_uid),
        "notes": [x.strip() for x in (raw.get("notes") or "").splitlines() if x.strip()],
        "nutrition": [x.strip() for x in (raw.get("nutritional_info") or "").splitlines() if x.strip()],
        "can_rate": day <= today
        and not meal.leftovers
        and svc.store.feedback().get(meal.recipe_uid) != "nein"
        and not any(r["uid"] == meal.recipe_uid and r["day"] == day for r in svc.store.ratings()),
        "back": "/?woche=naechste" if week_start_of(day) > week_start_of(today) else "/",
    }


def _why(svc: Tischlein, uid: str, day: date, last: dict, ratings: list[dict]) -> str:
    """A good reason for a dish from the rotation: "Kam gut an, zuletzt vor 5 Wochen"."""
    parts = []
    if svc.verdict([r for r in ratings if r["uid"] == uid and r["day"] < day]) == "gut":
        parts.append("kam gut an")
    if uid in last:
        weeks = (day - last[uid]).days // 7
        parts.append(f"zuletzt vor {weeks} {'Woche' if weeks == 1 else 'Wochen'}" if weeks else "zuletzt diese Woche")
    text = ", ".join(parts)
    return text[:1].upper() + text[1:]


def week_view(svc: Tischlein, which: str | None, today: date, toast: str = "", learned: str = "") -> dict:
    cfg = svc.config
    feedback = svc.store.feedback()
    recipes = {r.uid: r for r in svc.store.recipes()}
    starts = {"aktuell": svc.resolve_week("aktuell", today), "naechste": svc.resolve_week("naechste", today)}
    plans: dict[str, WeekPlan | None] = {k: svc.eaten_plan(v) for k, v in starts.items()}
    if which not in starts:
        which = "aktuell" if plans["aktuell"] or not plans["naechste"] else "naechste"
    shown, start = plans[which], starts[which]

    by_day = {m.day: m for m in shown.meals} if shown else {}
    portions = svc.week_servings(start)
    quick = svc.store.quickdays(start, start + timedelta(days=6))
    skip = svc.skip_map(start)
    ratings = svc.store.ratings()
    votes = svc.votes(start, start + timedelta(days=6))
    family = svc.family()
    notes = svc.use_notes(shown) if shown else {}
    last = svc.store.last_cooked(max(start, today))
    raw = svc.store.plan(start)  # as planned, without Nachträge
    changed_themes = svc.store.themedays(start, start + timedelta(days=6))
    # days of the weekly schedule, and those planned under an earlier one: they stay with their dish
    themes = {start + timedelta(days=rule.weekday): rule.theme for rule in cfg.days}
    scheduled = set(themes)
    for m in raw.meals if raw else []:
        themes.setdefault(m.day, m.theme)
    plan_days = sorted(themes)
    end = max([start + timedelta(days=4), *plan_days])
    shown_draft = bool(raw and raw.status == "entwurf")
    days = []
    for d in plan_days:
        meal = by_day.get(d)
        r = recipes.get(meal.recipe_uid) if meal and meal.recipe_uid else None
        planned = next((m for m in raw.meals if m.day == d), None) if raw else None
        logged = bool(meal and meal.logged)
        movable = bool(planned and not planned.leftovers and not logged and d >= today)
        cookable = bool(planned and planned.recipe_uid and not planned.skipped and not planned.leftovers and not logged)
        # the theme explains what the planner rolled; next to the family's own choice it only confuses
        own = bool(meal and (meal.chosen or meal.logged or meal.reason.startswith("Verschoben von")))
        in_season = svc.season_of(d.month).get(meal.recipe_uid, ([], []))[0] if meal and meal.recipe_uid else []
        day_votes = votes.get((meal.recipe_uid, d), []) if meal and meal.recipe_uid else []
        by_person = {x["person"]: x["verdict"] for x in day_votes}
        plain = not meal or not meal.reason or "Kinder-OK" in meal.reason
        rotation = bool(meal and meal.recipe_uid and plain and not own and not meal.is_new and not meal.leftovers)
        days.append(
            {
                "date": d,
                "weekday": WEEKDAY_NAMES[d.weekday()],
                "short": f"{d.day}.{d.month}.",
                "theme": changed_themes.get(d, themes[d]),
                "theme_changed": d in changed_themes,
                "show_theme": not own,
                "season": ", ".join(in_season) if meal and not meal.leftovers and not meal.skipped else "",
                "themes": svc.theme_choices(),
                "past": d < today,
                "why": _why(svc, meal.recipe_uid, d, last, ratings) if rotation else "",
                "use_note": notes.get(d, ""),
                "allergy": svc.allergies_in(meal.recipe_uid) if meal and not meal.skipped else "",
                "logged": bool(meal and meal.logged),
                "not_cooked": bool(meal and meal.logged and meal.skipped),
                "leftovers": bool(meal and meal.leftovers),
                "can_move": movable,
                "move_to": [
                    {"date": x, "label": WEEKDAY_NAMES[x.weekday()]}
                    for x in plan_days
                    if x != d and x >= today and not any(m.day == x and m.leftovers for m in raw.meals)
                ]
                if movable
                else [],
                "can_choose": bool(planned and not planned.skipped and d >= today and not (meal and meal.logged)),
                # Anderes Gericht is through the theme: the card points on to Rezept wählen
                "swap_done": d >= today and svc.swap_round_done(d),
                "can_theme": bool(
                    d >= today
                    and d in scheduled
                    and planned
                    and not planned.skipped
                    and not planned.leftovers
                    and not logged
                ),
                "can_leftovers": bool(
                    planned
                    and planned.recipe_uid
                    and not planned.skipped
                    and not planned.leftovers
                    and not logged
                    and d >= today
                    and svc.next_lunch(raw, d)
                ),
                "leftovers_next": bool(raw and svc.has_leftovers(raw, d)),
                "can_log": d <= today,
                # an approved week changes only on purpose: move, pick, Nachtrag; no re-rolling
                "can_swap": cookable and d >= today and shown_draft,
                "can_quick": cookable and d >= today and shown_draft,
                "can_free": bool(planned and not planned.skipped and not logged and d >= today),
                "meal": meal,
                "is_today": d == today,
                "kinder_ok": is_kid_ok(svc, r, feedback),
                "needs_feedback": bool(meal and meal.is_new and meal.recipe_uid and meal.recipe_uid not in feedback),
                "feedback": feedback.get(meal.recipe_uid) if meal and meal.recipe_uid else None,
                "free": bool(meal and meal.skipped) or (meal is None and d in skip),
                "free_reason": (meal.reason if meal and meal.skipped else skip.get(d, "")),
                "is_holiday": skip.get(d, "").startswith("Feiertag"),
                "can_rate": bool(meal and meal.recipe_uid and not meal.skipped and not meal.leftovers and d <= today),
                "rating": svc.verdict(day_votes),
                "divided": len({x["verdict"] for x in day_votes}) > 1,
                # one line per person, once there is more than one to ask
                "people": [{"id": m["id"], "name": m["shown"], "verdict": by_person.get(m["shown"])} for m in family]
                if len(family) > 1
                else [],
                "has_photo": bool(meal and meal.recipe_uid and meal.recipe_uid in svc_photos(svc)),
                "portions": portions.get(d),
                "quick": d in quick,
            }
        )
    extras = [m for m in shown.meals if m.day not in plan_days] if shown else []
    for x in days:
        actions = ("logged", "can_log", "can_swap", "can_choose", "can_quick", "can_leftovers", "can_theme", "can_free")
        x["has_menu"] = any(x[k] for k in actions) or bool(x["move_to"])
    planned = sum(1 for x in days if x["meal"] and x["meal"].recipe_uid)
    kid_in_plan = sum(1 for x in days if x["meal"] and x["kinder_ok"])

    hero = _hero(svc, plans, today, recipes, feedback)
    if shown and hero["meal"] in shown.meals:
        hero["draft"] = False  # the finding line below already says this plan waits for approval

    if not shown:
        finding = f"Für {span(start, end)} gibt es noch keinen Plan."
    elif shown.status == "entwurf":
        finding = f"Der Plan für {span(start, end)} wartet auf eure Freigabe."
    elif kid_in_plan == 0 and planned:
        finding = "Kein Gericht im Plan ist als Kinder-OK markiert."
    else:
        finding = f"Der Plan für {span(start, end)} steht im Kalender."
    if shown and planned and kid_in_plan == 0 and shown.status == "entwurf":
        finding += " Keines der Gerichte ist bisher Kinder-OK."

    return {
        "which": which,
        "start": start,
        "plan": shown,
        "days": days,
        "extras": [{"day": WEEKDAY_NAMES[m.day.weekday()], "date": m.day, "name": m.name} for m in extras],
        "range": span(start, end),
        "hero": hero,
        "today_line": long_date(today),
        "finding": finding,
        # only the note of the week that was just changed (meldung=<its Monday>)
        "toast": svc.last_change(start) if toast == start.isoformat() else None,
        # a rating just made this dish Kinder-OK: say so, with a way back
        "learned": recipes.get(learned) if learned and feedback.get(learned) == "ok" else None,
        "wishes": svc.wishes(),
        "use_up": _use_up(svc, shown, today),
        "paprika_plan": svc.paprika_plan_status(start),
        "new_tag": cfg.new_tag,
        "kid_tag": cfg.kid_tag,
        "sync_enabled": svc.paprika is not None,
        "first_run": svc.paprika is None and not recipes,
        "last_sync": svc.store.meta("last_sync"),
        "sync_error": svc.store.meta("last_sync_error"),
        "recipe_count": len(recipes),
    }


def _use_up(svc: Tischlein, plan: WeekPlan | None, today: date) -> list[dict]:
    """„Muss weg“: every entry with the day of this week that uses it, if one does."""
    hits, added = svc.use_up_hits(), svc.use_up_since()
    meals = [m for m in plan.meals if m.recipe_uid and not m.skipped and not m.leftovers] if plan else []
    out = []
    for word in svc.use_up(today):
        since = added.get(word, today)  # an earlier dish left it over
        day = next((m.day for m in meals if m.day >= since and word in hits.get(m.recipe_uid, ())), None)
        out.append({"word": word, "day": WEEKDAY_NAMES[day.weekday()] if day else ""})
    return out


def recipes_view(svc: Tischlein) -> dict:
    feedback = svc.store.feedback()
    recipes = sorted(svc.store.recipes(), key=lambda r: r.name.casefold())
    cfg = svc.config
    family = [cfg.kid_tag, cfg.new_tag]
    themes = list(cfg.themes)
    taken = {t.casefold() for t in family + themes}
    others = [c for c in svc.categories() if c.casefold() not in taken]
    wishes = set(svc.store.wishes())
    items = [recipe_json(svc, r, feedback, wishes) for r in recipes]
    index = svc.ingredient_index()
    for i in items:  # ingredient names for "what can I cook with ...?"; no amounts, no headings
        i["zutaten"] = index.get(i["uid"], [])
    mains = [i for i in items if i["hauptspeise"]]
    return {
        "proposals": svc.open_proposals(),
        "backlog": svc.proposal_backlog() if svc.llm() is not None else 0,
        "season": season.in_season(date.today().month),
        "data": {
            "recipes": items,
            "groups": [
                {"name": "Für die Familie", "tags": family},
                {"name": "Protein-Thema", "tags": themes},
                {"name": "Weitere Kategorien", "tags": others},
            ],
            "kidTag": cfg.kid_tag,
            "mainTag": svc.config.main_tag,
            "themes": themes,
            "canWrite": svc.paprika is not None,
            "rotationNeed": cfg.cooldown_weeks + 1,
        },
        "count": len(items),
        "kid_count": sum(1 for i in mains if i["kinder_ok"]),
        "main_count": len(mains),
        "untagged": sum(1 for i in mains if not i["themen"]),
        "last_sync": svc.store.meta("last_sync"),
    }


def settings_view(svc: Tischlein, base_url: str) -> dict:
    cal = svc.calendar_settings()
    https_url = f"{base_url}/kalender/{cal['token']}.ics"
    webcal_url = "webcal://" + https_url.split("://", 1)[1]
    # preview: the next planned meal (approved or draft), else a sample from the schedule
    today = date.today()
    preview = None
    for which in ("aktuell", "naechste"):
        p = svc.store.plan(svc.resolve_week(which, today))
        if p:
            preview = next((m for m in p.meals if m.day >= today and m.recipe_uid), None)
        if preview:
            break
    hour, minute = (int(x) for x in cal["uhrzeit"].split(":"))
    start = hour * 60 + minute
    end = start + cal["minuten"]
    return {
        "account": svc.paprika_account(),
        "llm": svc.llm_settings(),
        "family": svc.family(),
        "allergies": svc.allergies(),
        "allergic": len(svc.allergy_hits()),
        "unreadable": len(svc.unreadable_uids()) if svc.allergies() else 0,
        "schedule": _schedule(svc),
        "paprika_plan": svc.paprika_plan_on(),
        "dislikes": ", ".join(svc.family_dislikes()),
        "all_dislikes": svc.dislikes(),
        "bring_lists": svc.bring_lists(),
        "bring_list": svc.bring_list(),
        "ha": bool(svc.webhook_url),
        "avoided": len(svc.avoided_uids()),
        "sync_minutes": svc.config.sync_minutes,
        "auto_check": svc.store.meta("auto_check"),
        "last_sync": svc.store.meta("last_sync"),
        "sync_error": svc.store.meta("last_sync_error"),
        "recipe_count": len(svc.store.recipes()),
        "cal": cal,
        "https_url": https_url,
        "webcal_url": webcal_url,
        "preview": {
            "day": long_date(preview.day) if preview else "Nächster freigegebener Tag",
            "time": f"{start // 60:02d}:{start % 60:02d}–{end // 60 % 24:02d}:{end % 60:02d}",
            "dish": preview.name if preview else "Gericht aus dem Plan",
            "theme": preview.theme if preview else "",
        },
    }


def _schedule(svc: Tischlein) -> dict:
    """The weekly schedule as the settings form shows it."""
    cfg = svc.config
    by_day = {d.weekday: d.theme for d in cfg.days}
    known = {c.casefold() for c in svc.categories()}

    def weekly(when: tuple[int, str] | None) -> dict:
        return {"day": when[0] if when else None, "clock": when[1] if when else ""}

    return {
        "days": [
            {"key": key, "n": n, "label": WEEKDAY_NAMES[n], "theme": by_day.get(n, "")} for key, n in WEEKDAYS.items()
        ],
        "extra": ", ".join(cfg.extra_themes),
        "new_slot": cfg.new_slot,
        "cooldown": cfg.cooldown_weeks,
        "portions": cfg.portions,
        "pantry": ", ".join(cfg.pantry),
        "reminder": cfg.reminder_time,
        "morning": cfg.morning_time,
        "rating": cfg.rating_time,
        "draft": weekly(cfg.draft_time),
        "approve": weekly(cfg.approve_time),
        "changed": svc.schedule_changed(),
        "categories": svc.categories(),
        "missing": [t for t in cfg.themes if known and t.casefold() not in known],
    }


FREE_REASONS = ["Urlaub", "Auswärts essen", "Kita / Schule", "Essen noch da", "Kein Mittagessen"]


def dish_days(recipes: str, dishes: list[dict]) -> list[str]:
    """The cooking days ("Mo", "Mi") of the dishes an entry is for, in week order.

    The entry keeps its dishes as one text joined with ", ", and a dish name may itself hold a
    comma ("Spinat, Spiegelei und Salzkartoffeln"): whole names are matched, longest first, so a
    shorter name inside a longer one does not count twice.
    """
    rest = f", {recipes.casefold()}, "
    found = set()
    for d in sorted(dishes, key=lambda d: len(d["name"]), reverse=True):
        key = f", {d['name'].casefold()}, "
        if key in rest:
            rest = rest.replace(key, ", ", 1)
            found.add(id(d))
    days = [d["day"][:2] for d in dishes if id(d) in found]
    return list(dict.fromkeys(days))


def shopping_view(svc: Tischlein, week_start: date, which: str) -> dict:
    items = svc.store.shopping(week_start)
    groups: dict[str, list[dict]] = {}
    for i in items:
        name = i["group"] if not i["manual"] else "Eigene Einträge"
        groups.setdefault(name, []).append(i)
    plan = svc.eaten_plan(week_start)  # a day with a Nachtrag is over: nothing to buy for it
    photos = svc_photos(svc)
    dishes = (
        [
            {
                "name": m.name,
                "uid": m.recipe_uid,
                "day": WEEKDAY_NAMES[m.day.weekday()],
                "photo": m.recipe_uid in photos,
            }
            for m in sorted(plan.meals, key=lambda m: m.day)
            if m.recipe_uid and not m.skipped and not m.leftovers and not m.logged
        ]
        if plan
        else []
    )
    for i in items:
        i["days"] = [] if i["manual"] else dish_days(i["recipes"] or "", dishes)
    return {
        "which": which,
        "start": week_start,
        "range": week_span(week_start, plan),
        "groups": [{"name": g, "items": lst} for g, lst in groups.items()],
        "count": len(items),
        "open": sum(1 for i in items if not i["done"]),
        # also when every collected ingredient was deleted: then collecting again is "Neu sammeln"
        "generated": any(not i["manual"] for i in items) or bool(svc.store.removed_shopping(week_start)),
        # handed over to Bring yet and what changed since; the page script keeps it current
        "bring": svc.bring_status(week_start),
        "bring_name": next((x["name"] for x in svc.bring_lists() if x["entity_id"] == svc.bring_list()), ""),
        "dishes": dishes,
        "has_plan": bool(dishes),
        "connected": svc.paprika is not None or bool(svc.store.recipes()),
        "llm": svc.llm() is not None,
        "updating": svc.shopping_updating(week_start),
        # the list's state for the page script: tick and who ticked, per entry
        "state": {str(i["id"]): {"done": i["done"], "by": i["done_by"]} for i in items},
    }


def choose_view(svc: Tischlein, day: date, mode: str, query: str, today: date) -> dict:
    """Rezept wählen (mode "waehlen") or Nachtrag (mode "nachtrag") for one day."""
    week = svc.resolve_week(day.isoformat())
    which = (
        "aktuell"
        if week == svc.resolve_week("aktuell", today)
        else ("naechste" if week == svc.resolve_week("naechste", today) else day.isoformat())
    )
    plan = svc.eaten_plan(week)
    meal = next((m for m in plan.meals if m.day == day), None) if plan else None
    choices = svc.recipe_choices(day, query, hints=mode == "waehlen")
    groups = [{"title": "", "items": choices[:60]}]
    if mode == "waehlen":  # what Tischlein would not take itself comes last, in one group, with the reason
        titles = ["Passt zum Thema", "Andere Gerichte", "Würde Tischlein gerade nicht nehmen"]
        by_title: dict[str, list] = {t: [] for t in titles}
        for c in choices[:60]:
            by_title[titles[2] if c["hints"] else titles[0] if c["themed"] else titles[1]].append(c)
        groups = [{"title": t, "items": items} for t, items in by_title.items() if items]
    return {
        "mode": mode,
        "day": day,
        "today": today,
        "date": long_date(day),
        "theme": svc.theme_of(day),
        "meal": meal,
        "query": query,
        "choices": choices[:60],
        "groups": groups,
        "more": max(0, len(choices) - 60),
        "photos": svc_photos(svc),
        "which": which,
        "back": f"/?woche={which}#tag-{day.isoformat()}" if which in ("aktuell", "naechste") else "/rueckblick",
    }


def web_view(svc: Tischlein, url: str, kind: str = "") -> dict:
    """Preview of a Web-Rezept: the recipe, or why it cannot be read; and whether it is in Paprika.
    A cake (kind "kuchen") is offered no category and no day that would make it a lunch."""
    cake = kind == "kuchen"
    v = {"url": url, "recipe": None, "error": "", "existing": None, "categories": [], "days": [], "cake": cake}
    v["can_write"] = svc.paprika is not None
    if not url.strip():
        v["error"] = "Kein Link angegeben."
        return v
    try:
        v["existing"] = svc.find_source(url)
        recipe = svc.web_recipe(url)
    except ValueError as e:
        v["error"] = str(e)
        return v
    cfg = svc.config
    preset = {cfg.new_tag, cfg.main_tag} | ({recipe["theme"]} if recipe.get("theme") else set())
    v["recipe"] = recipe
    v["existing"] = v["existing"] or svc.find_source(recipe["source_url"])
    if cake:
        v["categories"] = [{"name": c, "on": c == cfg.cake_tag} for c in (cfg.cake_tag, cfg.new_tag, cfg.kid_tag)]
        return v
    v["categories"] = [{"name": c, "on": c in preset} for c in svc.web_categories()]
    days = svc.web_plan_days()
    planned = any(d["dish"] for d in days)
    for d in days:
        if d["free"]:
            d["note"] = f"Am {d['weekday']} gibt es kein Mittagessen: {d['free']}"
        elif d["dish"]:
            d["note"] = f"Ersetzt am {d['weekday']}: {d['dish']}"
        elif not planned:
            d["note"] = "Für nächste Woche gibt es noch keinen Plan; Tischlein legt den Entwurf an."
        else:
            d["note"] = f"Am {d['weekday']} ist noch nichts geplant."
    v["days"] = days
    return v


def ideas_view(svc: Tischlein, query: str = "", today: date | None = None, source: str = "", kind: str = "") -> dict:
    cfg = svc.config
    feedback = svc.store.feedback()
    source = source if source in webrecipe.SOURCES else "chefkoch"
    kind = kind if kind in webrecipe.KINDS else "gericht"
    produce = season.in_season((today or date.today()).month)
    if kind == "kuchen":
        produce = [p for p in produce if p in season.FOR_CAKE]
    results, search_error = [], ""
    if query.strip():
        try:
            results = svc.search_web(query, source, kind)
        except ValueError as e:
            search_error = str(e)

    trial = [r for r in svc.store.recipes() if r.has_tag(cfg.new_tag) and is_lunch(r, cfg) and r.uid not in feedback]
    return {
        "query": " ".join(query.split()),
        "results": results,
        "search_error": search_error,
        "source": source,
        "sources": webrecipe.SOURCES,
        "kind": kind,
        "kinds": webrecipe.KINDS,
        "season": produce[:8],
        "supply": svc.theme_supply(),
        "trial": sorted(trial, key=lambda r: r.name.casefold())[:6],
        "trial_count": len(trial),
        "new_tag": cfg.new_tag,
    }


def review_view(svc: Tischlein, today: date, weeks: int) -> dict:
    """What was cooked in the last `weeks` weeks, and what to cook again. An approved week counts as
    cooked unless the family said otherwise; of a draft only what they rated or added (Nachtrag)."""
    since = today - timedelta(weeks=weeks)
    recipes = {r.uid: r for r in svc.store.recipes()}
    feedback = svc.store.feedback()
    verdict_of = {key: svc.verdict(v) for key, v in svc.votes(since, today).items()}
    plans = [svc.eaten(p) for p in svc.store.plans() if since <= p.week_start <= today]
    for p in plans:
        if p.status != "freigegeben":
            p.meals = [m for m in p.meals if m.day <= today]  # the rest of a draft is still open
    known = {p.week_start for p in plans}
    for d, c in svc.store.cooked(since, today).items():  # Nachträge in weeks without a plan
        ws = week_start_of(d)
        if ws not in known and not c.nothing:
            known.add(ws)
            plans.append(WeekPlan(ws, "freigegeben", with_cooked([], svc.store.cooked(ws, ws + timedelta(days=6)))))

    def confirmed(m: Meal) -> bool:
        return m.logged or (m.recipe_uid, m.day) in verdict_of

    dishes = [
        (p, m)
        for p in plans
        for m in p.meals
        if (m.recipe_uid or m.logged) and not m.skipped and not m.leftovers and m.day <= today
    ]
    meals = [m for p, m in dishes if p.status == "freigegeben" or confirmed(m)]
    unconfirmed = [m for _, m in dishes if not confirmed(m)]

    themes: dict[str, int] = {}
    for m in meals:
        if m.theme:
            themes[m.theme] = themes.get(m.theme, 0) + 1
    top = max(themes.values(), default=0)

    counts = {"gut": 0, "mittel": 0, "schlecht": 0}
    for m in meals:  # per meal, however many people rated it; not what has since left its day
        if (m.recipe_uid, m.day) in verdict_of:
            counts[verdict_of[m.recipe_uid, m.day]] += 1

    last = svc.store.last_cooked(today + timedelta(days=1))
    loved = {r["uid"] for r in svc.store.ratings() if r["verdict"] == "gut"}
    favourites = [
        recipes[u]
        for u in recipes
        if (u in loved or is_kid_ok(svc, recipes[u], feedback))
        and recipes[u].has_tag(svc.config.main_tag)
        and feedback.get(u) != "nein"
        and (u not in last or (today - last[u]).days > 28)
    ]
    favourites.sort(key=lambda r: (last.get(r.uid, date.min), r.name.casefold()))

    weeks_out = []
    for p in sorted(plans, key=lambda p: p.week_start, reverse=True):
        if not any(m in meals or m in unconfirmed or (m.logged and m.skipped) for m in p.meals):
            continue  # nothing cooked that week (all free, or still ahead): nothing to look back on
        weeks_out.append(
            {
                "range": week_span(p.week_start, p),
                "draft": p.status != "freigegeben",
                "meals": [
                    {
                        "day": WEEKDAY_NAMES[m.day.weekday()][:2],
                        "name": m.name,
                        "theme": m.theme,
                        "skipped": m.skipped,
                        "reason": m.reason,
                        "is_new": m.is_new,
                        "leftovers": m.leftovers,
                        "logged": m.logged,
                        "verdict": verdict_of.get((m.recipe_uid, m.day)),
                        "uid": m.recipe_uid,
                        "date": m.day.isoformat(),
                        "unconfirmed": m in unconfirmed,
                        "not_cooked": m.logged and m.skipped,
                        "can_skip": m in unconfirmed,  # „Gab's nicht“ is about the planned dish
                        "can_rate": (m in meals or m in unconfirmed)
                        and bool(m.recipe_uid)
                        and (m.recipe_uid, m.day) not in verdict_of
                        and feedback.get(m.recipe_uid) != "nein",
                    }
                    for m in p.meals
                ],
            }
        )
    return {
        "weeks": weeks,
        "photos": svc_photos(svc),
        "cooked": len(meals),
        "unconfirmed": sum(1 for m in unconfirmed if m in meals),
        "distinct": len({m.recipe_uid or m.name.casefold() for m in meals}),
        "kid_share": round(
            100 * sum(1 for m in meals if is_kid_ok(svc, recipes.get(m.recipe_uid), feedback)) / len(meals)
        )
        if meals
        else 0,
        "new_tried": [m for m in meals if m.is_new],
        "themes": [
            {"name": t, "count": c, "pct": round(100 * c / top) if top else 0}
            for t, c in sorted(themes.items(), key=lambda x: -x[1])
        ],
        "ratings": counts,
        "favourites": favourites[:6],
        "favourites_more": max(0, len(favourites) - 6),
        "last": last,
        "week_list": weeks_out,
        "today": today,
    }


CHANGELOG = Path(__file__).parent / "changelog.md"


def changelog_view(current: str) -> dict:
    """Was ist neu: every version, newest first; the running one is marked."""
    releases = changelog.parse(CHANGELOG.read_text(encoding="utf-8"))
    return {
        "current": current,
        "releases": [
            {
                "version": r.version,
                "date": r.date,
                "current": r.version == current,
                "sections": [{"title": s.title, "lines": [changelog.inline(x) for x in s.lines]} for s in r.sections],
            }
            for r in releases
        ],
    }
