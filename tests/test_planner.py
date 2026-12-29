import random
from datetime import date, timedelta

import pytest

from tischlein.config import DayRule, PlanConfig
from tischlein.models import Meal, Recipe
from tischlein.planner import ANY_THEME, plan_week, week_start_of

MONDAY = date(2026, 11, 16)


def r(uid, *tags, rating=0):
    return Recipe(uid=uid, name=f"Rezept {uid}", tags=tags, rating=rating)


def cfg(*themes, new_slot=None, cooldown=2):
    return PlanConfig(
        days=tuple(DayRule(i, t) for i, t in enumerate(themes)),
        new_slot=new_slot,
        cooldown_weeks=cooldown,
    )


def by_day(meals):
    return {m.day.weekday(): m for m in meals}


def test_picks_recipe_with_theme_tag_for_each_day():
    recipes = [r("h", "Hähnchen", "Kinder-OK"), r("f", "Fisch", "Kinder-OK")]
    meals = by_day(plan_week(MONDAY, recipes, cfg("Hähnchen", "Fisch"), rng=random.Random(1)))
    assert meals[0].recipe_uid == "h"
    assert meals[1].recipe_uid == "f"


def test_prefers_kid_ok_and_falls_back_with_reason():
    recipes = [r("ok", "Fisch", "Kinder-OK"), r("adult", "Fisch", rating=5), r("l", "Linsen")]
    for seed in range(20):
        meal = plan_week(MONDAY, recipes, cfg("Fisch"), rng=random.Random(seed))[0]
        assert meal.recipe_uid == "ok"

    meal = plan_week(MONDAY, recipes, cfg("Linsen"), rng=random.Random(0))[0]
    assert meal.recipe_uid == "l"
    assert "Kinder-OK" in meal.reason


def test_no_recipe_twice_in_a_week():
    recipes = [r("a", "Fisch", "Kinder-OK"), r("b", "Fisch", "Kinder-OK")]
    meals = plan_week(MONDAY, recipes, cfg("Fisch", "Fisch"), rng=random.Random(3))
    assert {m.recipe_uid for m in meals} == {"a", "b"}


def test_respects_cooldown_and_relaxes_it_when_nothing_is_left():
    recipes = [r("recent", "Fisch", "Kinder-OK", rating=5), r("old", "Fisch", "Kinder-OK")]
    last = {"recent": MONDAY - timedelta(weeks=1), "old": MONDAY - timedelta(weeks=5)}
    for seed in range(20):
        assert plan_week(MONDAY, recipes, cfg("Fisch"), last, rng=random.Random(seed))[0].recipe_uid == "old"

    last = {"recent": MONDAY - timedelta(days=3), "old": MONDAY - timedelta(days=10)}
    meal = plan_week(MONDAY, recipes, cfg("Fisch"), last, rng=random.Random(0))[0]
    assert meal.recipe_uid == "old"  # least recently cooked
    assert "Cooldown" in meal.reason


def test_new_slot_prefers_new_recipe_matching_theme():
    recipes = [
        r("std", "Eier", "Kinder-OK"),
        r("new-other", "Fisch", "Neu"),
        r("new-eier", "Eier", "Neu"),
    ]
    meal = plan_week(MONDAY, recipes, cfg("Eier", new_slot=0), rng=random.Random(0))[0]
    assert meal.recipe_uid == "new-eier"
    assert meal.is_new
    assert "sichere Komponente" in meal.reason


def test_new_slot_takes_any_new_recipe_then_falls_back_to_rotation():
    recipes = [r("std", "Eier", "Kinder-OK"), r("new-other", "Fisch", "Neu", "Hauptspeisen")]
    assert plan_week(MONDAY, recipes, cfg("Eier", new_slot=0))[0].recipe_uid == "new-other"

    meal = plan_week(MONDAY, [r("std", "Eier", "Kinder-OK")], cfg("Eier", new_slot=0))[0]
    assert meal.recipe_uid == "std"
    assert not meal.is_new


def test_new_recipes_stay_out_of_regular_days():
    recipes = [r("new", "Fisch", "Neu", "Kinder-OK", rating=5), r("std", "Fisch", "Kinder-OK")]
    for seed in range(20):
        assert plan_week(MONDAY, recipes, cfg("Fisch"), rng=random.Random(seed))[0].recipe_uid == "std"


def test_feedback_overrides_tags():
    recipes = [r("tried", "Fisch", "Neu"), r("hated", "Fisch", "Kinder-OK", rating=5)]
    fb = {"tried": "ok", "hated": "nein"}
    meal = plan_week(MONDAY, recipes, cfg("Fisch"), feedback=fb, rng=random.Random(0))[0]
    assert meal.recipe_uid == "tried"
    assert meal.reason == ""  # counts as Kinder-OK now


def test_missing_theme_yields_placeholder():
    meal = plan_week(MONDAY, [], cfg("Fisch"))[0]
    assert meal.recipe_uid is None
    assert "Fisch" in meal.reason


def test_keep_preserves_days_and_blocks_their_recipes():
    recipes = [r("a", "Fisch", "Kinder-OK"), r("b", "Fisch", "Kinder-OK")]
    first = plan_week(MONDAY, recipes, cfg("Fisch", "Fisch"), rng=random.Random(0))
    kept = {first[0].day: first[0]}
    second = plan_week(MONDAY, recipes, cfg("Fisch", "Fisch"), keep=kept, rng=random.Random(99))
    assert second[0] == first[0]
    assert second[1].recipe_uid != first[0].recipe_uid


def test_week_start_must_be_monday():
    assert week_start_of(date(2026, 11, 19)) == MONDAY
    with pytest.raises(ValueError):
        plan_week(MONDAY + timedelta(days=1), [], cfg("Fisch"))


def test_exclude_forces_a_different_recipe():
    recipes = [r("a", "Fisch", "Kinder-OK", rating=5), r("b", "Fisch", "Kinder-OK")]
    for seed in range(10):
        meal = plan_week(MONDAY, recipes, cfg("Fisch"), exclude={"a"}, rng=random.Random(seed))[0]
        assert meal.recipe_uid == "b"


def test_new_slot_only_picks_lunch_dishes():
    """A new bread or cake must never become Thursday's lunch."""
    cfg_ = PlanConfig(days=(DayRule(0, "Eier"),), new_slot=0, extra_themes=("Fisch",))
    bread = r("brot", "Brot", "Neu")
    cake = r("kuchen", "Kuchen", "Neu", rating=5)
    main_new = r("haupt", "Hauptspeisen", "Neu")
    themed_new = r("fisch", "Fisch", "Neu")
    std = r("std", "Eier", "Kinder-OK")
    for seed in range(20):
        meal = plan_week(MONDAY, [bread, cake, std], cfg_, rng=random.Random(seed))[0]
        assert meal.recipe_uid == "std" and not meal.is_new
        meal = plan_week(MONDAY, [bread, cake, main_new, themed_new, std], cfg_, rng=random.Random(seed))[0]
        assert meal.recipe_uid in {"haupt", "fisch"} and meal.is_new


def test_skipped_days_get_no_meal_and_keep_their_reason():
    recipes = [r("a", "Fisch", "Kinder-OK"), r("b", "Fisch", "Kinder-OK")]
    meals = plan_week(
        MONDAY, recipes, cfg("Fisch", "Fisch"), skip={MONDAY: "Feiertag: Pfingstmontag"}, rng=random.Random(0)
    )
    assert meals[0].skipped and meals[0].recipe_uid is None
    assert meals[0].reason == "Feiertag: Pfingstmontag"
    assert meals[1].recipe_uid in {"a", "b"} and not meals[1].skipped


def test_rating_weights_shift_the_choice():
    recipes = [r("loved", "Fisch", "Kinder-OK"), r("meh", "Fisch", "Kinder-OK")]
    picks = [
        plan_week(MONDAY, recipes, cfg("Fisch"), weights={"loved": 3.0, "meh": 0.2}, rng=random.Random(s))[0].recipe_uid
        for s in range(200)
    ]
    assert picks.count("loved") > 150


def test_avoided_recipes_stay_out_unless_nothing_else_is_left():
    recipes = [r("pilz", "Fisch", "Kinder-OK"), r("ok", "Fisch", "Kinder-OK")]
    for seed in range(20):
        meal = plan_week(MONDAY, recipes, cfg("Fisch"), rng=random.Random(seed), avoid={"pilz"})[0]
        assert meal.recipe_uid == "ok"
    only = plan_week(MONDAY, [recipes[0]], cfg("Fisch"), rng=random.Random(0), avoid={"pilz"})[0]
    assert only.recipe_uid == "pilz" and "mögen" in only.reason


def test_quick_days_prefer_dishes_up_to_30_minutes():
    slow = Recipe(uid="slow", name="Gulasch", tags=("Fleisch", "Kinder-OK"), total_time="2 Std.")
    fast = Recipe(uid="fast", name="Wraps", tags=("Fleisch", "Kinder-OK"), total_time="25 Min.")
    tagged = Recipe(uid="tag", name="Toast", tags=("Fleisch", "Kinder-OK", "Schnell"))
    for seed in range(20):
        meal = plan_week(MONDAY, [slow, fast], cfg("Fleisch"), rng=random.Random(seed), quick={MONDAY})[0]
        assert meal.recipe_uid == "fast"
    assert (
        plan_week(MONDAY, [slow, tagged], cfg("Fleisch"), rng=random.Random(0), quick={MONDAY})[0].recipe_uid == "tag"
    )
    fallback = plan_week(MONDAY, [slow], cfg("Fleisch"), rng=random.Random(0), quick={MONDAY})[0]
    assert fallback.recipe_uid == "slow" and "schnell" in fallback.reason.casefold()


def test_minutes_reads_paprika_times():
    from tischlein.planner import minutes

    assert minutes("25 Min.") == 25 and minutes("1 Std. 15 Min.") == 75 and minutes("1:30") == 90
    assert minutes("45 mins") == 45 and minutes("2 Stunden") == 120 and minutes("") is None
    assert minutes("1h30") == 90 and minutes("1 1/2 Std.") == 90 and minutes("1,5 Std.") == 90
    assert minutes("1½ Std.") == 90 and minutes("1 ½ Std.") == 90 and minutes("½ Std.") == 30
    assert minutes("10 Min. + 20 Min. Backzeit") == 30


def test_quick_new_slot_day_takes_only_a_quick_new_dish():
    slow_new = Recipe(uid="sn", name="Schmorbraten", tags=("Fleisch", "Neu"), total_time="2 Std.")
    regular = Recipe(uid="q", name="Wraps", tags=("Fleisch", "Kinder-OK"), total_time="20 Min.")
    meal = plan_week(MONDAY, [slow_new, regular], cfg("Fleisch", new_slot=0), rng=random.Random(0), quick={MONDAY})[0]
    assert meal.recipe_uid == "q" and not meal.is_new


def test_themenwechsel_replaces_the_weekly_theme_of_one_day():
    recipes = [r("h", "Hähnchen", "Kinder-OK"), r("f", "Fisch", "Kinder-OK")]
    meals = plan_week(MONDAY, recipes, cfg("Hähnchen", "Hähnchen"), themes={MONDAY: "Fisch"}, rng=random.Random(0))
    assert (meals[0].recipe_uid, meals[0].theme) == ("f", "Fisch")
    assert meals[1].recipe_uid == "h"


def test_any_theme_takes_any_kid_ok_lunch_dish():
    recipes = [r("f", "Fisch", "Kinder-OK"), r("cake", "Kuchen", "Kinder-OK")]
    for seed in range(10):
        week = cfg("Hähnchen", "Fisch")
        meal = plan_week(MONDAY, recipes, week, themes={MONDAY: ANY_THEME}, rng=random.Random(seed))[0]
        assert meal.recipe_uid == "f"


def test_new_slot_uses_the_changed_theme():
    recipes = [r("nf", "Fisch", "Neu"), r("nh", "Hähnchen", "Neu"), r("h", "Hähnchen", "Kinder-OK")]
    week = cfg("Hähnchen", "Fisch", new_slot=0)
    for seed in range(10):
        meal = plan_week(MONDAY, recipes, week, themes={MONDAY: "Fisch"}, rng=random.Random(seed))[0]
        assert meal.recipe_uid == "nf" and meal.is_new


def test_a_new_dish_picked_by_hand_fills_the_new_slot():
    recipes = [r("n1", "Fisch", "Neu"), r("n2", "Hähnchen", "Neu"), r("h", "Hähnchen", "Kinder-OK")]
    picked = Meal(MONDAY + timedelta(days=1), "n1", "Rezept n1", "Fisch", is_new=True, chosen=True)
    meals = plan_week(MONDAY, recipes, cfg("Hähnchen", "Fisch", new_slot=0), keep={picked.day: picked})
    assert meals[0].recipe_uid == "h" and not meals[0].is_new


def test_two_days_with_one_theme_fall_back_when_the_kid_ok_dish_is_taken():
    recipes = [r("ok", "Fisch", "Kinder-OK"), r("adult", "Fisch")]
    meals = plan_week(MONDAY, recipes, cfg("Fisch", "Fisch"), rng=random.Random(0))
    assert [m.recipe_uid for m in meals] == ["ok", "adult"]
    assert "Kinder-OK" in meals[1].reason


def test_never_plans_a_forbidden_recipe_even_when_nothing_else_is_left():
    recipes = [r("erdnuss", "Fisch", "Kinder-OK", rating=5), r("ok", "Fisch")]
    for seed in range(20):
        meal = plan_week(MONDAY, recipes, cfg("Fisch"), rng=random.Random(seed), forbidden={"erdnuss"})[0]
        assert meal.recipe_uid == "ok"
    alone = plan_week(MONDAY, recipes[:1], cfg("Fisch"), rng=random.Random(0), forbidden={"erdnuss"})[0]
    assert alone.recipe_uid is None


def test_what_must_go_and_open_packs_raise_the_chance():
    recipes = [r("lauch", "Fisch", "Kinder-OK"), r("b", "Fisch", "Kinder-OK"), r("c", "Fisch", "Kinder-OK")]

    def share(**more):
        picks = [plan_week(MONDAY, recipes, cfg("Fisch"), rng=random.Random(s), **more)[0] for s in range(300)]
        return sum(m.recipe_uid == "lauch" for m in picks) / len(picks)

    assert share() < 0.45 < 0.65 < share(use_up={"lauch": frozenset({"Lauch"})})
    # an open pack only counts once another dish of the week has opened it
    packs = {"lauch": frozenset({"Sahne"}), "m": frozenset({"Sahne"})}
    monday = Meal(MONDAY, "m", "Montag", "Pasta")
    two = cfg("Pasta", "Fisch")

    def tuesday(keep):
        picks = [plan_week(MONDAY, recipes, two, rng=random.Random(s), keep=keep, packs=packs)[1] for s in range(300)]
        return sum(m.recipe_uid == "lauch" for m in picks) / len(picks)

    assert tuesday({MONDAY: monday}) > tuesday({}) + 0.08


def test_kept_meals_outside_the_schedule_stay_in_the_week():
    saturday = MONDAY + timedelta(days=5)
    keep = {saturday: Meal(saturday, "s", "Samstag", "Fisch")}
    meals = plan_week(MONDAY, [r("a", "Fisch")], cfg("Fisch"), rng=random.Random(0), keep=keep)
    assert [m.day.weekday() for m in meals] == [0, 5]


def test_what_a_dish_before_the_entry_left_over_still_must_go():
    recipes = [r("sahne", "Fisch", "Kinder-OK"), r("b", "Fisch", "Kinder-OK"), r("c", "Fisch", "Kinder-OK")]
    use_up = {"m": frozenset({"Sahne"}), "sahne": frozenset({"Sahne"})}
    keep = {MONDAY: Meal(MONDAY, "m", "Montag", "Pasta")}

    def share(since):
        picks = [
            plan_week(
                MONDAY,
                recipes,
                cfg("Pasta", "Fisch"),
                rng=random.Random(s),
                keep=keep,
                use_up=use_up,
                use_up_since={"Sahne": since},
            )[1]
            for s in range(300)
        ]
        return sum(m.recipe_uid == "sahne" for m in picks) / len(picks)

    assert share(MONDAY) < 0.45 < 0.65 < share(MONDAY + timedelta(days=1))
