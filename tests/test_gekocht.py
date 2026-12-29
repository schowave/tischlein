"""Gekocht oder nicht: „Gab's nicht“, Bewertung als Bestätigung, Entwürfe im Rückblick."""

from datetime import timedelta

import pytest
from test_alltag import DAY, MONDAY, meals
from test_familie import build, web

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
