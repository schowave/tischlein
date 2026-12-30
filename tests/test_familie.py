"""Familie, Allergien, Muss weg, Vorbereitung, Wochenschema, Bewertung pro Person, Paprika-Plan, Störungen."""

import json
import random
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from test_alltag import DAY, MONDAY, NEXT, Hook, meals
from test_tagging import WritablePaprika
from test_tagging import client as paprika_client

from tischlein import allergens, ingredients
from tischlein.app import create_app
from tischlein.config import PlanConfig, apply_schedule
from tischlein.models import Recipe
from tischlein.paprika_sync import PaprikaError
from tischlein.prep import prep_tasks
from tischlein.service import Tischlein
from tischlein.store import Store
from tischlein.views import choose_view, review_view, shopping_view, week_view

RECIPES = {
    "h1": ("Hähnchen-Bowl", ("Hähnchen", "Kinder-OK", "Hauptspeisen"), "400 g Hähnchen\n1 Zwiebel"),
    "h2": ("Lauch-Hähnchen", ("Hähnchen", "Hauptspeisen"), "500 g Hähnchen\n1 Stange Lauch\n100 ml Sahne"),
    "l1": ("Linsen-Dal", ("Hülsenfrüchte", "Kinder-OK"), "250 g Linsen\n100 g Sahne"),
    "l2": ("Linsen mit Erdnuss", ("Hülsenfrüchte",), "250 g Linsen\n50 g Erdnüsse"),
    "f1": ("Lachs", ("Fisch", "Kinder-OK"), "600 g TK-Lachs"),
    "e1": ("Pizza", ("Eier/Quark",), "1 Würfel Hefe\n500 g Mehl"),
    "p1": ("Spaghetti", ("Pasta/Reis", "Kinder-OK"), "500 g Spaghetti"),
}


def build(paprika=None):
    store = Store(":memory:")
    for uid, (name, tags, text) in RECIPES.items():
        store.upsert_recipe(Recipe(uid, name, tags), uid, {"uid": uid, "name": name, "ingredients": text})
    cfg = PlanConfig(new_slot=None, holiday_state="BW")
    return Tischlein(store, cfg, rng=random.Random(3), paprika=paprika)


@pytest.fixture
def svc():
    return build()


def web(svc, today=MONDAY):
    return TestClient(create_app(svc, auto_sync=False, today=lambda: today))


BROWSER = {"accept": "text/html,application/xhtml+xml"}


# Allergien und Abneigungen ------------------------------------------------------------


@pytest.mark.parametrize(
    ("word", "ingredient", "hit"),
    [
        ("Erdnuss", "Erdnüsse", True),
        ("Nüsse", "Walnüsse", True),
        ("Nüsse", "Muskatnuss", False),
        ("Nüsse", "Erdnüsse", True),
        ("Laktose", "Crème fraîche", True),
        ("Laktose", "Kokosmilch", False),
        ("Laktose", "Butternut-Kürbis", False),
        ("Gluten", "Paniermehl", True),
        ("Ei", "Eier", True),
        ("Ei", "Eisbergsalat", False),
        ("Ei", "Reis", False),
        ("Eier", "1 Ei(er)", True),
        ("Eier", "Eiklar", True),
        ("Gluten", "400 g Rigatoni", True),
        ("Gluten", "2 EL Sojasauce", True),
        ("Laktose", "100 g Cheddar", True),
        ("Laktose", "Crème double", True),
        ("Fisch", "Matjes", True),
        ("Fisch", "Tintenfisch", False),
        ("Nüsse", "100 g Schokolade (mit Haselnüssen)", True),
        ("Gluten", "1 kg mehligkochende Kartoffeln", False),
        ("Eier", "1 TL Mayoran", False),
        ("Laktose", "Abrieb einer Zitrone", False),
        ("Nüsse", "1 Butternusskürbis", False),
        ("Kiwi", "Kiwis", True),
        ("Meeresfrüchte", "Garnelen", True),
        ("Gluten", "100 g Haferflocken", True),
        ("Gluten", "330 ml Bier", True),
        ("Gluten", "100 g Graupen", True),
        ("Gluten", "1 EL Schweineschmalz", False),
        ("Gluten", "Küchengarn", False),
        ("Nüsse", "50 g Macadamia", True),
        ("Milch", "150 g Yogurt", True),
        ("Milch", "4 Hähnchenoberschenkel", False),
        ("Milch", "1 Granatapfel", False),
        # what the family types instead of the group's name
        ("Fische", "200 g Lachs", True),
        ("Lactose", "200 ml Sahne", True),
        ("Laktoseintoleranz", "200 ml Sahne", True),
        ("Milchzucker", "100 g Emmentaler", True),
        ("Zöliakie", "400 g Spaghetti", True),
        ("Nussallergie", "Walnüsse", True),
        ("Gluten", "100 g Emmentaler", False),
        ("Eis", "1 Ei", False),
        ("Kiwiallergie", "2 Kiwis", True),
        ("Gluten", "Schäferpastete", False),
        ("Gluten", "Schlemmerfilet", False),
        ("Gluten", "200 g Bierschinken", False),
        ("Gluten", "Malzbier", True),
        ("Milch", "800 g Rinderoberschale", False),
    ],
)
def test_allergies_find_the_foods_that_contain_them(word, ingredient, hit):
    assert bool(allergens.containing([word], {"x": [ingredient]})) is hit


def test_an_allergy_keeps_a_dish_out_of_the_plan_but_by_hand_it_only_says_so(svc):
    mia = svc.add_member("Mia", child=True)
    svc.save_member(mia, "Mia", True, "", "Erdnuss")
    for _ in range(15):
        assert "l2" not in {m.recipe_uid for m in svc.generate(MONDAY, today=MONDAY).meals}
    hints = {c["uid"]: c["hints"] for c in svc.recipe_choices(DAY[1])}
    assert "Allergie: Erdnuss" in hints["l2"]
    assert meals(svc.choose(DAY[1], "l2", today=MONDAY))[DAY[1]].recipe_uid == "l2"
    svc.add_wish("l2", today=MONDAY)  # a wish is by hand too, and the plan names the allergy
    wished = [m for m in svc.generate(NEXT, today=MONDAY).meals if m.recipe_uid == "l2"]
    assert wished

    def card(day):
        return next(d for d in week_view(svc, None, MONDAY)["days"] if d["date"] == day)

    assert card(DAY[1])["allergy"] == "Erdnuss"
    svc.move(DAY[1], DAY[3], today=MONDAY)  # the warning goes with the dish
    assert card(DAY[3])["allergy"] == "Erdnuss" and "Allergie: Erdnuss" in web(svc).get("/").text
    assert "Allergie: Erdnuss" in web(svc).get(f"/kochen/{DAY[3]}").text


def test_an_allergy_is_also_found_in_brackets_and_in_the_name(svc):
    svc.store.upsert_recipe(
        Recipe("n1", "Brownie", ("Fisch",)), "n", {"uid": "n1", "ingredients": "100 g Schokolade (mit Haselnüssen)"}
    )
    svc.store.upsert_recipe(Recipe("n2", "Walnuss-Pesto", ("Fisch",)), "n", {"uid": "n2", "ingredients": ""})
    svc.save_member(svc.add_member("Mia", child=True), "Mia", True, "", "Nüsse")
    assert {"n1", "n2", "l2"} <= svc.allergy_hits().keys()


def test_dislikes_of_each_person_count_next_to_the_common_ones(svc):
    svc.save_dislikes("Lauch")
    ben = svc.add_member("Ben")
    svc.save_member(ben, "Ben", False, "Zwiebeln, Lauch", "")
    assert svc.dislikes() == ["Lauch", "Zwiebeln"] and svc.avoided_uids() == {"h1", "h2"}
    assert svc.family_dislikes() == ["Lauch"]
    with pytest.raises(ValueError, match="gibt es schon"):
        svc.add_member("ben")
    assert ingredients.naming(["Crème fraîche"], {"a": ["Crème fraîche"], "b": ["Creme"]}).keys() == {"a"}


@pytest.mark.parametrize(
    ("word", "found"),
    [
        ("Reis", {"Reis", "Basmatireis"}),  # not "Kartoffelbrei", not "glutenfrei"
        ("Lauch", {"Lauch"}),  # not "Knoblauch", not "Schnittlauch"
        ("Erbsen", {"Erbsen"}),
        ("Pilze", {"Steinpilze"}),
        ("Knoblauch", {"Knoblauch"}),
        ("Kichererbsen", {"Kichererbsen"}),
        ("Milch", {"Milch"}),
        ("Butter", {"Knoblauchbutter"}),  # an own food only as itself; what starts with it is still a compound
    ],
)
def test_a_word_finds_its_own_food_and_no_look_alike(word, found):
    foods = (
        "Reis Basmatireis Kartoffelbrei Lauch Knoblauch Schnittlauch Erbsen Kichererbsen Steinpilze Milch Kokosmilch "
        "Knoblauchbutter"
    ).split()
    index = {f: [f] for f in [*foods, "Hefe glutenfrei"]}
    assert set(ingredients.naming([word], index)) == found


# Muss weg, angebrochene Packungen ---------------------------------------------------------


def test_what_must_go_expires_and_names_its_day(svc, monkeypatch):
    svc.add_use_up("Lauch, Mango", today=MONDAY)
    svc.add_use_up("lauch", today=DAY[1])  # known already
    assert svc.use_up(MONDAY + timedelta(days=14)) == ["Lauch", "Mango"]
    assert svc.use_up(MONDAY + timedelta(days=15)) == []
    monkeypatch.setattr("tischlein.service.USE_UP_DAYS", 10_000)  # the week of this test is long over
    svc.generate(MONDAY, today=MONDAY)
    svc.choose(DAY[0], "h2", today=MONDAY)
    v = week_view(svc, None, MONDAY)
    assert v["use_up"] == [{"word": "Lauch", "day": "Montag"}, {"word": "Mango", "day": ""}]
    assert "Verbraucht Lauch" in svc.use_notes(svc.store.plan(MONDAY))[DAY[0]]
    svc.remove_use_up("Lauch")
    assert "Lauch" not in json.loads(svc.store.meta("muss_weg"))


def test_dishes_that_share_an_open_pack_say_so(svc):
    svc.generate(MONDAY, today=MONDAY)
    svc.choose(DAY[0], "h2", today=MONDAY)
    svc.choose(DAY[1], "l1", today=MONDAY)
    notes = svc.use_notes(svc.store.plan(MONDAY))
    assert "Teilt sich Sahne mit Dienstag" in notes[DAY[0]] and "mit Montag" in notes[DAY[1]]


def test_opened_packs_look_at_the_scaled_amount():
    assert ingredients.opened_packs("100 ml Sahne\n1/2 Stange Lauch") == {"Sahne", "Lauch"}
    assert ingredients.opened_packs("100 ml Sahne", 2) == frozenset()  # the whole pack
    assert ingredients.opened_packs("500 g TK-Lauch\n1 TL getrocknetes Basilikum") == frozenset()


# Vorbereitung -----------------------------------------------------------------------------


def test_preparation_is_ticked_off_and_leaves_the_messages(svc):
    svc.generate(MONDAY, today=MONDAY)
    svc.set_status(MONDAY, "freigegeben", notify=False)
    client = web(svc, DAY[1])  # Lachs is tomorrow
    info = client.get("/api/morgen").json()
    (task,) = info["aufgaben"]
    assert info["vorbereitung"] == [task["text"]] and "Erledigt" in client.get("/").text
    body = {"datum": info["datum"], "aufgabe": task["aufgabe"]}
    assert client.post("/api/vorbereitung", json=body).json() == {"ok": True}
    assert client.get("/api/morgen").json()["vorbereitung"] == []
    assert "Doch offen" in client.get("/").text
    assert client.post("/api/vorbereitung", json={**body, "aufgabe": "x"}).status_code == 404

    svc.store.upsert_recipe(
        Recipe("f2", "Garnelen", ("Fisch",)), "g", {"uid": "f2", "ingredients": "300 g TK-Garnelen"}
    )
    svc.choose(DAY[2], "f2", today=DAY[1])  # another frozen dish: nothing of it is thawed yet
    assert client.get("/api/morgen").json()["aufgaben"][0]["aufgabe"] == task["aufgabe"]


def test_big_frozen_pieces_start_two_days_ahead_and_dough_in_the_morning(svc):
    svc.store.upsert_recipe(
        Recipe("f1", "Braten", ("Fisch", "Kinder-OK")), "neu", {"uid": "f1", "ingredients": "1,5 kg TK-Braten"}
    )
    assert [t.days_before for t in prep_tasks("1,5 kg TK-Braten", "")] == [2]
    svc.generate(MONDAY, today=MONDAY)
    svc.set_status(MONDAY, "freigegeben", notify=False)
    hook = Hook(svc)
    assert svc.reminder_tick(datetime(2026, 11, 16, 18, 5))
    assert "am Mittwoch heute schon" in hook.sent[0]["nachricht"]
    assert hook.sent[0]["aufgaben"][-1]["datum"] == DAY[2].isoformat()

    thursday = datetime(2026, 11, 19, 8, 5)
    assert not svc.morning_tick(datetime(2026, 11, 18, 8, 5))  # nothing to do on Wednesday morning
    assert svc.morning_tick(thursday) and not svc.morning_tick(thursday)
    assert hook.sent[-1]["art"] == "vorbereitung" and "Pizza" in hook.sent[-1]["nachricht"]


# Reste -----------------------------------------------------------------------------------


def test_leftovers_keep_the_portions_and_need_no_preparation(svc):
    svc.generate(MONDAY, today=MONDAY)
    assert svc.week_servings(MONDAY)[DAY[2]]["servings"] == 4
    svc.set_leftovers(DAY[2], True)
    assert svc.week_servings(MONDAY)[DAY[2]] == {"base": 4, "servings": 4, "custom": False}
    svc.set_servings(DAY[2], 6)  # chosen by hand: stays
    assert svc.week_servings(MONDAY)[DAY[2]] == {"base": 4, "servings": 6, "custom": True}
    svc.set_servings(DAY[2], 4)
    assert svc.week_servings(MONDAY)[DAY[2]]["custom"] is False
    thursday = svc.day_info(DAY[3])
    assert thursday["reste"] and thursday["vorbereitung"] == []


def test_a_nachtrag_instead_of_the_dish_plans_its_reste_tag_anew(svc):
    svc.generate(MONDAY, today=MONDAY)
    svc.set_leftovers(DAY[0], True)
    svc.set_status(MONDAY, "freigegeben", notify=False)
    svc.log_cooked(DAY[0], name="Pizza bestellt", today=DAY[0])
    tuesday = meals(svc.store.plan(MONDAY))[DAY[1]]
    assert not tuesday.leftovers and tuesday.recipe_uid in {"l1", "l2"}
    assert f"Dienstag jetzt {tuesday.name}" in svc.last_change(MONDAY)["label"]
    svc.undo(MONDAY)
    assert meals(svc.store.plan(MONDAY))[DAY[1]].leftovers and not svc.store.cooked()

    svc.log_cooked(DAY[0], name="Pizza bestellt", today=DAY[2])  # Tuesday is over: it was eaten as planned
    assert meals(svc.store.plan(MONDAY))[DAY[1]].leftovers


# Bewertung pro Person -------------------------------------------------------------------------


def test_each_person_rates_and_the_meal_counts_once(svc):
    for name, child in (("Anna", False), ("Mia", True)):
        svc.add_member(name, child)
    svc.generate(MONDAY, today=MONDAY)
    client = web(svc, DAY[0])
    mia = next(m["id"] for m in svc.family() if m["name"] == "Mia")
    data = {"rezept_uid": "h1", "tag": DAY[0].isoformat(), "urteil": "schlecht", "fuer": mia}
    svc.choose(DAY[0], "h1", today=MONDAY)
    svc.set_status(MONDAY, "freigegeben", notify=False)
    assert client.post("/bewertung", data=data).status_code == 200
    svc.rate("h1", DAY[0], "gut", "Anna")
    day = next(d for d in week_view(svc, None, DAY[0])["days"] if d["date"] == DAY[0])
    assert day["rating"] == "mittel" and day["divided"]
    assert {p["name"]: p["verdict"] for p in day["people"]} == {"Mia": "schlecht", "Anna": "gut"}
    assert svc.rating_weights()["h1"] == pytest.approx(1.0)
    assert review_view(svc, DAY[0], 4)["ratings"] == {"gut": 0, "mittel": 1, "schlecht": 0}
    page = client.get("/").text
    assert "Einzeln bewerten" in page and "Mia: Kam nicht an" in page
    assert client.post("/bewertung", data={**data, "fuer": 999}).status_code == 404

    svc.save_member(mia, "Mia Sophie", True, "", "")  # what she rated follows her new name
    assert {r["person"] for r in svc.store.ratings()} == {"Anna", "Mia Sophie"}


def test_with_children_entered_their_gut_makes_a_dish_kinder_ok(svc):
    svc.add_member("Anna")
    svc.add_member("Mia", child=True)
    assert svc.rate("h2", DAY[0], "gut", "Anna") is False
    assert svc.store.feedback().get("h2") != "ok"
    assert svc.rate("h2", DAY[0], "gut", "Mia") is True  # after an adult's rating too
    assert svc.store.feedback()["h2"] == "ok"
    assert svc.rate("l2", DAY[1], "gut") is True  # nobody named: the family's
    svc.rate("e1", DAY[1], "gut", "Anna")
    assert svc.rate("e1", NEXT, "gut", "Mia") is True  # an adult's rating weeks ago does not count as the first


# Wochenschema ---------------------------------------------------------------------------------


def schedule_form(**changes):
    form = {f"thema_{d}": "" for d in ("mo", "di", "mi", "do", "fr", "sa", "so")}
    form.update(thema_mo="Fisch", thema_sa="Pasta/Reis", cooldown="1", portionen="5", vorrat="Salz, Öl")
    form.update(weitere_themen="Hähnchen", neu_slot="", uhrzeit="19:00", entwurf_tag="do", entwurf="16:00")
    return {**form, **changes}


def test_weekly_schedule_from_the_settings(svc):
    svc.generate(MONDAY, today=MONDAY)
    before = [m.name for m in svc.store.plan(MONDAY).meals]
    client = web(svc)
    page = client.post("/einstellungen/wochenschema", data=schedule_form()).text
    assert "Wochenschema gespeichert" in page and "Zurück zu tischlein.toml" in page
    cfg = Tischlein(svc.store, PlanConfig(new_slot=None)).config  # also after a restart
    assert [(d.weekday, d.theme) for d in cfg.days] == [(0, "Fisch"), (5, "Pasta/Reis")]
    assert cfg.portions == 5 and cfg.draft_time == (3, "16:00") and cfg.approve_time is None and not cfg.rating_time

    v = week_view(svc, "aktuell", MONDAY)  # planned under the old schedule: every day keeps its card
    assert [d["meal"].name for d in v["days"][:5]] == before
    assert v["days"][1]["theme"] == "Hülsenfrüchte"
    svc.set_day_free(DAY[1], "Urlaub")  # a day the schedule no longer has can still be changed
    assert meals(svc.store.plan(MONDAY))[DAY[1]].skipped
    assert meals(svc.set_day_cooking(DAY[1]))[DAY[1]].recipe_uid in {"l1", "l2"}
    assert [m.day.weekday() for m in svc.generate(NEXT, today=MONDAY).meals] == [0, 5]
    assert week_view(svc, "naechste", MONDAY)["range"].startswith("23.–28.")

    assert (
        "Mindestens ein Wochentag"
        in client.post("/einstellungen/wochenschema", data=schedule_form(thema_mo="", thema_sa="")).text
    )
    assert "Bitte eine Zahl" in client.post("/einstellungen/wochenschema", data=schedule_form(portionen="x")).text
    client.post("/einstellungen/wochenschema/zurueck")
    assert len(svc.config.days) == 5 and not svc.schedule_changed()


def test_schedule_needs_the_new_slot_on_a_planned_day():
    data = {"tage": [{"tag": "mo", "thema": "Fisch"}], "plan": {"neu_slot": "di"}}
    with pytest.raises(ValueError, match="Neu-Slot"):
        apply_schedule(PlanConfig(), data)


# Kalender, API, Seiten ------------------------------------------------------------------------


def test_calendar_links_to_the_dish_and_can_hold_the_preparation(svc):
    svc.generate(MONDAY, today=MONDAY)
    svc.set_status(MONDAY, "freigegeben", notify=False)
    client = web(svc)
    text = client.get("/kalender.ics").text.replace("\r\n ", "")
    assert f"URL:http://testserver/kochen/{DAY[2]}" in text and "Vorbereitung: " in text
    assert text.count("BEGIN:VEVENT") == 5
    svc.save_calendar_settings("Essen", "12:00", 45, prep=True)
    text = client.get("/kalender.ics").text
    assert "SUMMARY:Vorbereiten: " in text and "DTSTART:20261117T180000" in text


def test_plan_api_tells_free_leftover_and_logged_days(svc):
    svc.generate(MONDAY, today=MONDAY)
    svc.set_leftovers(DAY[2], True)
    svc.set_day_free(DAY[4], "Urlaub")
    client = web(svc)
    client.post("/nachtrag", data={"tag": DAY[0].isoformat(), "name": "Pizza"})
    days = client.get("/api/plan", params={"woche": MONDAY.isoformat()}).json()["mahlzeiten"]
    assert days[0]["nachgetragen"] and days[0]["portionen"] is None
    assert days[2]["portionen"] == 4 and days[2]["link"] == f"/kochen/{DAY[2]}"
    assert days[3]["reste"] and days[4]["frei"] and days[4]["link"] is None


def test_shopping_leaves_out_a_day_that_was_cooked_differently(svc):
    svc.generate(MONDAY, today=MONDAY)
    svc.log_cooked(DAY[0], "h2", "", today=MONDAY)
    assert "Montag" not in [d["day"] for d in shopping_view(svc, MONDAY, "aktuell")["dishes"]]


def test_browser_gets_a_page_for_an_error_and_scripts_get_json(svc):
    client = web(svc)
    page = client.get("/gibtsnicht", headers=BROWSER)
    assert page.status_code == 404 and "Diese Seite gibt es nicht" in page.text and "Zur Woche" in page.text
    assert "ist kein Gericht geplant" in client.get(f"/kochen/{MONDAY}", headers=BROWSER).text
    assert client.get("/kochen/unsinn", headers=BROWSER).status_code == 422
    assert client.get("/gibtsnicht").json() == {"detail": "Not Found"}
    assert client.get("/api/gibtsnicht", headers=BROWSER).json()["detail"] == "Not Found"


def test_first_steps_go_away_for_good_and_help_opens(svc):
    client = web(svc)
    assert "So läuft die Woche" in client.get("/").text
    assert "So läuft die Woche" not in client.post("/einfuehrung/schliessen", data={"woche": "aktuell"}).text
    assert "So läuft die Woche" not in client.get("/").text
    assert "Hähnchen" in client.get("/hilfe").text


def test_choices_come_in_three_groups_each_once(svc):
    svc.generate(MONDAY, today=MONDAY)
    titles = [g["title"] for g in choose_view(svc, DAY[1], "waehlen", "", MONDAY)["groups"]]
    assert len(titles) == len(set(titles)) and titles[-1] == "Würde Tischlein gerade nicht nehmen"


def test_rating_in_the_cooking_view_and_the_review(svc):
    svc.generate(MONDAY, today=MONDAY)
    svc.set_status(MONDAY, "freigegeben", notify=False)
    client = web(svc, DAY[1])
    assert "Kam nicht an" in client.get(f"/kochen/{DAY[1]}").text
    assert "Kam nicht an" not in client.get(f"/kochen/{DAY[2]}").text.split('class="cook"')[1]
    monday = meals(svc.store.plan(MONDAY))[DAY[0]]
    assert f"wie-war-{DAY[0]}" in client.get("/rueckblick").text
    data = {"rezept_uid": monday.recipe_uid, "tag": DAY[0].isoformat(), "urteil": "mittel"}
    r = client.post("/bewertung", data={**data, "zurueck": "/rueckblick?wochen=4"}, follow_redirects=False)
    assert r.headers["location"] == "/rueckblick?wochen=4"
    assert f"wie-war-{DAY[0]}" not in client.get("/rueckblick").text
    r = client.post("/bewertung", data={**data, "zurueck": "//evil.example"}, follow_redirects=False)
    assert r.headers["location"] == "/"


# Störungen, Paprika-Plan -------------------------------------------------------------------------


def test_a_fault_is_reported_once_after_three_failures_and_again_after_a_success(svc):
    hook = Hook(svc)
    for _ in range(5):
        svc._fault("paprika", "Paprika ist weg")
    assert [p["art"] for p in hook.sent] == ["stoerung"]
    svc._fault_over("paprika")
    svc._fault("paprika", "Paprika ist weg")
    assert len(hook.sent) == 1


def test_paprika_plan_is_opt_in_and_sends_only_what_changed():
    fake = WritablePaprika()
    sent = []
    svc = build(paprika_client(fake))
    svc.paprika.save_meals = lambda entries: sent.append([dict(e) for e in entries])
    svc.paprika.notify = lambda: None
    svc.generate(MONDAY, today=MONDAY)
    svc.set_status(MONDAY, "freigegeben", notify=False)
    client = web(svc)
    assert "In den Paprika-Plan" not in client.get("/").text
    with pytest.raises(ValueError):
        svc.send_to_paprika_plan(MONDAY)
    svc.set_paprika_plan(True)
    assert "In den Paprika-Plan" in client.get("/").text

    assert svc.send_to_paprika_plan(MONDAY) == 5 and svc.send_to_paprika_plan(MONDAY) == 0
    uids = {e["date"]: e["uid"] for e in sent[0]}
    assert len(set(uids.values())) == 5 and not any(e["deleted"] for e in sent[0])
    svc.set_day_free(DAY[4], "Urlaub")
    svc.choose(DAY[0], "h2" if sent[0][0]["recipe_uid"] == "h1" else "h1", today=MONDAY)
    assert "Paprika-Plan aktualisieren" in client.get("/").text
    svc.send_to_paprika_plan(MONDAY)
    assert {(e["date"], e["uid"], e["deleted"]) for e in sent[1]} == {
        (DAY[0].isoformat(), uids[DAY[0].isoformat()], False),
        (DAY[4].isoformat(), uids[DAY[4].isoformat()], True),
    }

    def refuse(_entries):
        raise PaprikaError("nein")

    def no_notice():
        raise PaprikaError("500")

    svc.paprika.notify = no_notice  # the entries are there: no error, and nothing is sent twice
    svc.set_day_free(DAY[2], "Urlaub")
    assert svc.send_to_paprika_plan(MONDAY) == 1 and svc.send_to_paprika_plan(MONDAY) == 0

    accepted = svc.paprika.save_meals

    def lost(entries):
        accepted(entries)
        raise PaprikaError("Zeitüberschreitung")

    svc.store.set_meta(f"paprika_plan:{MONDAY}", "")
    svc.paprika.save_meals = lost
    with pytest.raises(PaprikaError):
        svc.send_to_paprika_plan(MONDAY)
    svc.paprika.save_meals = accepted
    svc.send_to_paprika_plan(MONDAY)
    assert {e["uid"] for e in sent[-1]} == {e["uid"] for e in sent[-2]}

    svc.paprika.save_meals = refuse
    svc.set_day_free(DAY[3], "Urlaub")
    assert client.post(f"/plaene/{MONDAY}/paprika-plan").status_code == 409
    assert svc.paprika_plan_status(MONDAY)["offen"] == 1  # nothing was noted as sent
