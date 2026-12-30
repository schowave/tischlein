"""Gekocht oder nicht: „Gab's nicht“, Bewertung als Bestätigung, Entwürfe im Rückblick."""

import re
import time
from datetime import timedelta

import pytest
from test_alltag import DAY, MONDAY, meals
from test_familie import build, web

from tischlein.models import Recipe
from tischlein.views import review_view, week_view

FRIDAY = DAY[4]


@pytest.fixture
def svc():
    s = build()
    s.generate(MONDAY, today=MONDAY)
    return s


def approve(svc):
    svc.set_status(MONDAY, "freigegeben", notify=False)


def dish(svc, day):
    return meals(svc.store.plan(MONDAY))[day]


def test_a_dish_that_was_not_cooked_does_not_count(svc):
    approve(svc)
    monday = dish(svc, DAY[0])
    assert svc.store.last_cooked(FRIDAY)[monday.recipe_uid] == DAY[0]
    client = web(svc, today=DAY[1])
    r = client.post("/api/nicht-gekocht", json={"datum": DAY[0].isoformat()})
    assert r.json() == {"ok": True, "gericht": monday.name}
    assert monday.recipe_uid not in svc.store.last_cooked(FRIDAY)
    assert review_view(svc, DAY[1], 4)["cooked"] == 1  # only Tuesday
    card = week_view(svc, "aktuell", DAY[1])["days"][0]
    assert card["free"] and card["not_cooked"] and not card["can_rate"]
    assert card["free_reason"] == f"Nicht gekocht, geplant war {monday.name}"
    assert f"SUMMARY:{monday.name}" not in client.get("/kalender.ics").text
    assert "Doch gekocht" in client.get("/").text

    client.post(f"/nachtrag/{DAY[0]}/entfernen", data={"woche": "aktuell"})
    assert svc.store.last_cooked(FRIDAY)[monday.recipe_uid] == DAY[0]
    assert svc.last_change(MONDAY)["label"] == "Montag: doch gekocht"


def test_not_cooked_needs_a_dish_that_is_not_ahead_and_not_rated(svc):
    approve(svc)
    client = web(svc, today=DAY[1])
    assert client.post("/api/nicht-gekocht", json={"datum": DAY[2].isoformat()}).status_code == 400
    svc.rate_day(DAY[0], "gut")
    r = client.post("/api/nicht-gekocht", json={"datum": DAY[0].isoformat()})
    assert r.status_code == 400 and "schon bewertet" in r.json()["detail"]
    svc.set_not_cooked(DAY[1], today=DAY[1])
    assert client.post("/api/nicht-gekocht", json={"datum": DAY[1].isoformat()}).status_code == 404
    assert client.post("/api/bewertung", json={"datum": DAY[1].isoformat(), "urteil": "gut"}).status_code == 404


def test_without_the_dish_there_are_no_leftovers(svc):
    svc.set_leftovers(DAY[0], True)
    approve(svc)
    svc.set_not_cooked(DAY[0], today=DAY[0])
    tuesday = dish(svc, DAY[1])
    assert not tuesday.leftovers and tuesday.recipe_uid in {"l1", "l2"}
    assert f"Dienstag jetzt {tuesday.name}" in svc.last_change(MONDAY)["label"]
    svc.undo(MONDAY)
    assert dish(svc, DAY[1]).leftovers and not svc.store.cooked()


def test_doch_gekocht_brings_the_leftovers_back(svc):
    svc.set_leftovers(DAY[0], True)
    approve(svc)
    monday = dish(svc, DAY[0])
    svc.set_not_cooked(DAY[0], today=DAY[0])
    svc.remove_cooked(DAY[0])
    tuesday = dish(svc, DAY[1])
    assert tuesday.leftovers and tuesday.recipe_uid == monday.recipe_uid
    assert svc.last_change(MONDAY)["label"] == "Montag: doch gekocht, Reste wieder am Dienstag"
    svc.undo(MONDAY)  # and that step back: not cooked again, Tuesday with its own dish
    assert svc.store.cooked()[DAY[0]].nothing and not dish(svc, DAY[1]).leftovers


def test_doch_gekocht_leaves_a_reste_tag_the_family_touched(svc):
    svc.set_leftovers(DAY[0], True)
    approve(svc)
    svc.set_not_cooked(DAY[0], today=DAY[0])
    other = next(u for u in ("l1", "l2", "h2") if u != dish(svc, DAY[1]).recipe_uid)
    svc.choose(DAY[1], other, today=DAY[0])
    svc.remove_cooked(DAY[0])
    assert not dish(svc, DAY[1]).leftovers and dish(svc, DAY[1]).recipe_uid == other


@pytest.mark.parametrize("touch", ["rated", "nachtrag", "chosen", "monday_free"])
def test_doch_gekocht_leaves_a_reste_tag_that_went_on(svc, touch):
    svc.set_leftovers(DAY[0], True)
    approve(svc)
    svc.set_not_cooked(DAY[0], today=DAY[0])
    tuesday = dish(svc, DAY[1])
    if touch == "rated":
        svc.rate_day(DAY[1], "gut")
    elif touch == "nachtrag":
        svc.log_cooked(DAY[1], name="Pizza bestellt", today=DAY[1])
    elif touch == "chosen":  # the same dish, but now the family's own choice
        svc.choose(DAY[1], tuesday.recipe_uid, today=DAY[0])
    else:  # the plan as a page from before could leave it
        svc.store.set_skipday(DAY[0], "Kita")
        svc._replan_day(DAY[0])
    r = web(svc, today=DAY[1]).post(f"/nachtrag/{DAY[0]}/entfernen", data={"woche": "aktuell"}, follow_redirects=False)
    assert r.status_code == 303 and not svc.store.cooked(DAY[0], DAY[0])
    assert not dish(svc, DAY[1]).leftovers and dish(svc, DAY[1]).recipe_uid == tuesday.recipe_uid


def test_a_day_that_was_not_cooked_is_not_planned_anew(svc):
    approve(svc)
    monday = dish(svc, DAY[0])
    svc.set_not_cooked(DAY[0], today=DAY[0])
    client = web(svc, today=DAY[0])
    other = next(r.uid for r in svc.store.recipes() if r.uid != monday.recipe_uid)
    for path, data in [
        (f"/tage/{DAY[0]}/frei", {"grund": "Kita"}),
        (f"/tage/{DAY[0]}/schnell", {"an": "1"}),
        (f"/tage/{DAY[0]}/reste", {"an": "1"}),
        (f"/tage/{DAY[0]}/thema", {"thema": "Fisch"}),
        (f"/tage/{DAY[0]}/rezept", {"rezept_uid": other}),
        (f"/tage/{DAY[0]}/verschieben", {"nach": DAY[2].isoformat()}),
        (f"/tage/{DAY[2]}/verschieben", {"nach": DAY[0].isoformat()}),
    ]:
        r = client.post(path, data=data)
        assert r.status_code == 400 and "Doch gekocht" in r.json()["detail"], path
    with pytest.raises(ValueError, match="Doch gekocht"):
        svc.swap(MONDAY, DAY[0])
    assert dish(svc, DAY[0]) == monday and svc.store.cooked()[DAY[0]].nothing


def test_rueckgaengig_does_not_reach_behind_a_rating(svc):
    approve(svc)
    svc.set_not_cooked(DAY[0], today=DAY[0])
    svc.remove_cooked(DAY[0])
    assert svc.last_change(MONDAY)["label"] == "Montag: doch gekocht"
    svc.rate_day(DAY[0], "gut")
    assert svc.last_change(MONDAY) is None  # else the rated dish would be „Gab's nicht“ again
    assert not svc.store.cooked()


def test_a_rated_reste_tag_is_no_second_cooking(svc):
    svc.set_leftovers(DAY[0], True)
    approve(svc)
    monday = dish(svc, DAY[0])
    svc.rate(monday.recipe_uid, DAY[1], "gut")
    svc.set_status(MONDAY, "entwurf", notify=False)  # of a draft only ratings count
    assert svc.store.last_cooked(FRIDAY) == {}


def test_a_nachtrag_is_not_what_gabs_nicht_is_about(svc):
    approve(svc)
    monday = dish(svc, DAY[0])
    planned = {m.recipe_uid for m in svc.store.plan(MONDAY).meals}
    eaten = next(r.uid for r in svc.store.recipes() if r.uid not in planned)
    svc.log_cooked(DAY[0], eaten, today=DAY[0])
    client = web(svc, today=DAY[0])
    r = client.post("/api/nicht-gekocht", json={"datum": DAY[0].isoformat()})
    assert r.status_code == 400 and "nachgetragen" in r.json()["detail"]
    assert svc.store.cooked()[DAY[0]].recipe_uid == eaten
    assert svc.store.last_cooked(FRIDAY)[eaten] == DAY[0] and monday.recipe_uid not in svc.store.last_cooked(FRIDAY)
    for page in ("/", f"/kochen/{DAY[0]}", "/rueckblick"):  # the dish can be rated, but not called off
        text = client.get(page).text
        assert 'action="/bewertung"' in text and 'action="/nicht-gekocht"' not in text, page
    saturday = DAY[0] + timedelta(days=5)  # a day without a plan
    svc.log_cooked(saturday, name="Grillen", today=saturday)
    assert web(svc, today=saturday).post("/api/nicht-gekocht", json={"datum": saturday.isoformat()}).status_code == 404
    assert web(svc, today=saturday).post("/api/nicht-gekocht", json={"datum": "2026-11-09"}).status_code == 404


def test_a_day_that_was_not_cooked_offers_only_doch_gekocht(svc):
    approve(svc)
    monday = dish(svc, DAY[0])
    client = web(svc, today=DAY[0])
    for page in ("/", f"/kochen/{DAY[0]}"):
        assert 'action="/nicht-gekocht"' in client.get(page).text, page
    svc.set_not_cooked(DAY[0], today=DAY[0])
    page = client.get("/").text
    assert "Doch gekocht" in page and f'action="/tage/{DAY[0]}/kochen"' not in page
    assert client.post(f"/tage/{DAY[0]}/kochen", data={"woche": "aktuell"}).status_code == 400
    assert dish(svc, DAY[0]) == monday  # an approved week is not rolled anew
    stale = {"rezept_uid": monday.recipe_uid, "tag": DAY[0].isoformat(), "urteil": "gut"}
    assert client.post("/bewertung", data=stale).status_code == 400  # a page from before, on another phone
    assert not svc.store.ratings()
    assert client.get(f"/kochen/{DAY[0]}").status_code == 404
    assert client.get(f"/api/plan?woche={MONDAY}").json()["mahlzeiten"][0]["frei"]


def test_a_rating_counts_only_for_the_dish_of_its_day(svc):
    monday = dish(svc, DAY[0])
    svc.rate_day(DAY[0], "gut")
    other = "l1" if monday.recipe_uid != "l1" else "l2"
    svc.choose(DAY[0], other, today=DAY[0])
    assert svc.store.last_cooked(FRIDAY) == {}
    v = review_view(svc, DAY[1], 4)
    assert v["cooked"] == 0 and v["ratings"] == {"gut": 0, "mittel": 0, "schlecht": 0}
    svc.choose(DAY[0], monday.recipe_uid, today=DAY[0])  # back on its day, the rating counts again
    assert svc.store.last_cooked(FRIDAY) == {monday.recipe_uid: DAY[0]}


def test_not_cooked_in_a_draft(svc):
    client = web(svc, today=DAY[1])
    monday = dish(svc, DAY[0])
    assert client.post("/api/nicht-gekocht", json={"datum": DAY[0].isoformat()}).json()["gericht"] == monday.name
    assert svc.store.last_cooked(FRIDAY) == {} and review_view(svc, DAY[1], 4)["cooked"] == 0
    svc.generate(MONDAY, today=DAY[1])  # Neu planen keeps the answer
    assert svc.store.cooked()[DAY[0]].nothing


def test_a_week_where_nothing_was_cooked_still_offers_doch_gekocht(svc):
    approve(svc)
    for d in DAY:
        svc.set_not_cooked(d, today=FRIDAY)
    v = review_view(svc, FRIDAY, 4)
    assert v["cooked"] == 0 and [m["not_cooked"] for m in v["week_list"][0]["meals"]] == [True] * 5
    assert web(svc, today=FRIDAY).get("/rueckblick").text.count("Doch gekocht") == 5


def test_a_rating_confirms_and_the_rest_says_so(svc):
    approve(svc)
    svc.rate_day(DAY[0], "gut")
    v = review_view(svc, DAY[1], 4)
    assert v["cooked"] == 2 and v["unconfirmed"] == 1
    assert [m["unconfirmed"] for m in v["week_list"][0]["meals"]] == [False, True, False, False, False]
    page = web(svc, today=DAY[1]).get("/rueckblick").text
    assert page.count('class="rw-verdict">nicht bestätigt') == 1


def test_of_a_draft_only_what_was_rated_counts(svc):
    assert svc.store.last_cooked(FRIDAY) == {}
    v = review_view(svc, DAY[1], 4)
    assert v["cooked"] == 0 and v["week_list"][0]["draft"] and len(v["week_list"][0]["meals"]) == 2
    monday = dish(svc, DAY[0])
    svc.rate_day(DAY[0], "mittel")
    assert svc.store.last_cooked(FRIDAY) == {monday.recipe_uid: DAY[0]}
    v = review_view(svc, DAY[1], 4)
    assert v["cooked"] == 1 and v["ratings"]["mittel"] == 1 and v["unconfirmed"] == 0

    for seed in range(6):  # planning the rest anew leaves the eaten dish where it was
        svc.rng.seed(seed)
        svc.generate(MONDAY, today=DAY[1])
        assert dish(svc, DAY[0]).recipe_uid == monday.recipe_uid


def test_a_nachtrag_overrules_the_rating_of_the_planned_dish(svc):
    approve(svc)
    planned = dish(svc, DAY[0]).recipe_uid
    svc.rate_day(DAY[0], "gut")
    svc.log_cooked(DAY[0], name="Pizza bestellt", today=DAY[0])
    assert planned not in svc.store.last_cooked(FRIDAY)


def test_from_the_rueckblick_and_back(svc):
    approve(svc)
    client = web(svc, today=DAY[1])
    back = {"zurueck": "/rueckblick?wochen=8"}
    r = client.post("/nicht-gekocht", data={"tag": DAY[0].isoformat(), **back}, follow_redirects=False)
    assert r.headers["location"] == "/rueckblick?wochen=8"
    assert "Nicht gekocht, geplant war" in client.get("/rueckblick").text
    r = client.post(f"/nachtrag/{DAY[0]}/entfernen", data=back, follow_redirects=False)
    assert r.headers["location"] == "/rueckblick?wochen=8" and not svc.store.cooked()
    late = client.post("/nicht-gekocht", data={"tag": (DAY[1] + timedelta(days=1)).isoformat()})
    assert late.status_code == 400


def test_rezept_waehlen_leaves_what_was_eaten(svc):
    approve(svc)
    monday, tuesday = dish(svc, DAY[0]), dish(svc, DAY[1])
    svc.rate_day(DAY[1], "gut")
    for seed in range(4):  # the same dish again on Friday: Monday keeps what was cooked
        svc.rng.seed(seed)
        svc.choose(FRIDAY, monday.recipe_uid, today=DAY[2])
        assert dish(svc, DAY[0]) == monday and dish(svc, FRIDAY).recipe_uid == monday.recipe_uid
        svc.choose(DAY[3], tuesday.recipe_uid, today=DAY[1])  # rated today already
        assert dish(svc, DAY[1]) == tuesday


def test_day_actions_check_what_the_page_checked(svc):
    svc.set_leftovers(DAY[0], True)
    reste = dish(svc, DAY[1])
    with pytest.raises(ValueError, match="Reste-Tag"):
        svc.swap(MONDAY, DAY[1])
    quick = Recipe("q1", "Schnelle Linsen", ("Hülsenfrüchte", "Kinder-OK", "Schnell"))
    svc.store.upsert_recipe(quick, "q1", {"uid": "q1", "name": quick.name, "ingredients": "250 g Linsen"})
    for seed in range(4):
        svc.rng.seed(seed)
        svc.set_quick(DAY[1], True)
        assert dish(svc, DAY[1]) == reste
    client = web(svc)
    monday = dish(svc, DAY[0])
    r = client.post(f"/tage/{DAY[0]}/kochen", data={"woche": "aktuell"})  # a page from before
    assert r.status_code == 400 and "wird schon gekocht" in r.json()["detail"]
    assert dish(svc, DAY[0]) == monday
    svc.set_day_free(DAY[2], "Kita")
    svc.set_day_cooking(DAY[2])
    assert not dish(svc, DAY[2]).skipped


def test_rezept_waehlen_leaves_the_leftovers_of_what_was_eaten(svc):
    svc.set_leftovers(DAY[1], True)
    approve(svc)
    tuesday, reste = dish(svc, DAY[1]), dish(svc, DAY[2])
    for seed in range(3):  # Wednesday, the Reste-Tag: the same dish once more on Friday
        svc.rng.seed(seed)
        svc.choose(FRIDAY, tuesday.recipe_uid, today=DAY[2])
        assert dish(svc, DAY[1]) == tuesday and dish(svc, DAY[2]) == reste


def test_the_page_rates_only_what_was_on_the_table(svc):
    approve(svc)
    client = web(svc, today=DAY[2])

    def rate(uid, day):
        return client.post("/bewertung", data={"rezept_uid": uid, "tag": day.isoformat(), "urteil": "gut"})

    monday, tuesday = dish(svc, DAY[0]), dish(svc, DAY[1])
    planned = {m.recipe_uid for m in svc.store.plan(MONDAY).meals}
    eaten = next(r.uid for r in svc.store.recipes() if r.uid not in planned)
    svc.log_cooked(DAY[0], eaten, today=DAY[0])
    assert rate(monday.recipe_uid, DAY[0]).status_code == 400  # replaced by the Nachtrag
    assert rate(eaten, DAY[0]).status_code == 200
    svc.store.set_skipday(DAY[1], "Kita")
    svc._replan_day(DAY[1])
    assert rate(tuesday.recipe_uid, DAY[1]).status_code == 400  # a free day now
    assert [(r["uid"], r["day"]) for r in svc.store.ratings()] == [(eaten, DAY[0])]


def test_the_shopping_page_says_when_it_was_rendered(svc):
    """einkauf.js compares it with the page its remembered ticks belong to (offline, from the cache)."""
    before = int(time.time() * 1000)
    page = web(svc).get("/einkauf").text
    stamp = int(re.search(r'x-data="shopping\(.*, (\d+)\)"', page).group(1))
    assert before <= stamp <= int(time.time() * 1000)
