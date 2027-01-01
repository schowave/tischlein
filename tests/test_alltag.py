"""Saison im Plan, Kinder-OK aus Bewertungen, Meldungen, Wunschliste, Vorschläge und Stöbern."""

import json
import random
from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from tischlein import season
from tischlein.app import create_app
from tischlein.config import PlanConfig, parse_config
from tischlein.models import Recipe
from tischlein.service import Tischlein
from tischlein.store import Store
from tischlein.views import dish_days, review_view, week_view

MONDAY = date(2026, 11, 16)
NEXT = MONDAY + timedelta(weeks=1)
DAY = [MONDAY + timedelta(days=i) for i in range(5)]
RECIPES = {
    "h1": ("Hähnchen-Bowl", ("Hähnchen", "Kinder-OK", "Hauptspeisen"), "400 g Hähnchen\n1 Zwiebel"),
    "h2": ("Lauch-Hähnchen", ("Hähnchen", "Hauptspeisen"), "500 g Hähnchen\n2 Stangen Lauch"),
    "h3": ("Spargel-Hähnchen", ("Hähnchen", "Kinder-OK", "Hauptspeisen"), "500 g Hähnchen\n500 g Spargel"),
    "f1": ("Fischstäbchen", ("Fisch", "Kinder-OK"), "1 Packung Fischstäbchen"),
    "l1": ("Linsen-Dal", ("Hülsenfrüchte", "Kinder-OK"), "250 g Linsen"),
    "p1": ("Spaghetti", ("Pasta/Reis", "Kinder-OK"), "500 g Spaghetti"),
    "e1": ("Pfannkuchen", ("Eier/Quark", "Kinder-OK"), "4 Eier\n500 ml Milch"),
    "x1": ("Gemüsepfanne", ("Hauptspeisen",), "1 Zucchini\n2 Paprika\n200 g Feta"),
}


class Hook:
    """Collects what would go to Home Assistant."""

    def __init__(self, svc):
        self.sent = []
        svc.webhook_url = "http://ha.invalid/hook"
        svc._post_webhook = lambda payload: self.sent.append(payload) or True


@pytest.fixture
def svc():
    store = Store(":memory:")
    for uid, (name, tags, ingredients) in RECIPES.items():
        store.upsert_recipe(Recipe(uid, name, tags), uid, {"uid": uid, "name": name, "ingredients": ingredients})
    return Tischlein(store, PlanConfig(new_slot=None, holiday_state="BW"), rng=random.Random(3))


def meals(plan):
    return {m.day: m for m in plan.meals}


# Saison ---------------------------------------------------------------------------


def test_season_weights_the_plan_but_never_rules_a_dish_out(svc):
    weights = svc.plan_weights(MONDAY)  # November
    assert weights["h2"] == season.IN_SEASON and weights["h3"] == season.OUT_OF_SEASON
    assert "h1" not in weights
    assert svc.plan_weights(date(2027, 5, 3))["h3"] == season.IN_SEASON  # asparagus in May
    svc.generate(MONDAY)
    assert meals(svc.choose(DAY[0], "h3", today=MONDAY))[DAY[0]].recipe_uid == "h3"  # by hand always works


def test_season_combines_with_the_ratings(svc):
    svc.rate("h2", MONDAY - timedelta(days=7), "gut")
    assert svc.plan_weights(MONDAY)["h2"] == pytest.approx(1.6 * season.IN_SEASON)


def test_week_shows_the_season_and_hides_the_theme_next_to_own_choices(svc):
    svc.generate(MONDAY)
    svc.choose(DAY[0], "h2", today=MONDAY)
    days = {d["date"]: d for d in week_view(svc, "aktuell", MONDAY)["days"]}
    assert days[DAY[0]]["season"] == "Lauch" and not days[DAY[0]]["show_theme"]
    assert days[DAY[2]]["show_theme"] and days[DAY[2]]["season"] == ""


# Kinder-OK aus Bewertungen ------------------------------------------------------------


def test_first_gut_makes_a_dish_kinder_ok_and_can_be_taken_back(svc):
    assert svc.rate("h2", MONDAY, "gut") is True
    assert svc.store.feedback()["h2"] == "ok"
    assert svc.rate("h2", MONDAY + timedelta(days=7), "gut") is False  # only the first time
    svc.unlearn_kid_ok("h2")
    assert "h2" not in svc.store.feedback()
    with pytest.raises(ValueError):
        svc.unlearn_kid_ok("h2")
    assert svc.rate("h2", MONDAY + timedelta(days=14), "gut") is False  # the family's no stands
    assert "h2" not in svc.store.feedback()


def test_gut_after_an_earlier_rating_teaches_nothing(svc):
    svc.rate("h2", MONDAY, "schlecht")
    assert svc.rate("h2", MONDAY + timedelta(days=7), "gut") is False
    assert "h2" not in svc.store.feedback()


def test_a_neu_dish_joins_the_rotation_as_before_without_the_announcement(svc):
    svc.store.upsert_recipe(Recipe("n1", "Shakshuka", ("Eier/Quark", "Neu")), "n", {})
    assert svc.rate("n1", MONDAY, "gut") is False
    assert svc.store.feedback()["n1"] == "ok"
    with pytest.raises(ValueError):
        svc.unlearn_kid_ok("n1")


def test_gut_for_a_kinder_ok_dish_and_ging_so_change_nothing(svc):
    assert svc.rate("h1", MONDAY, "gut") is False
    assert svc.rate("h2", MONDAY, "mittel") is False
    assert svc.store.feedback() == {}


def test_rating_page_says_kinder_ok_with_a_way_back(svc):
    client = TestClient(create_app(svc, auto_sync=False), follow_redirects=False)
    stale = {"rezept_uid": "h2", "tag": MONDAY.isoformat(), "urteil": "gut"}
    assert client.post("/bewertung", data=stale).status_code == 400  # not on the table that day
    assert client.post("/bewertung", data={**stale, "rezept_uid": "gibtsnicht", "urteil": "nie"}).status_code == 400
    assert not svc.store.ratings() and not svc.store.feedback()
    svc.generate(MONDAY)
    svc.choose(MONDAY, "h2", today=MONDAY)
    r = client.post("/bewertung", data=stale)
    assert "gelernt=h2" in r.headers["location"]
    page = client.get(r.headers["location"]).text
    assert "Lauch-Hähnchen ist jetzt Kinder-OK" in page and "/rezepte/h2/kinder-ok-zurueck" in page
    assert client.post("/rezepte/h2/kinder-ok-zurueck").status_code == 303
    assert "h2" not in svc.store.feedback()


# Meldungen --------------------------------------------------------------------------


def test_wie_wars_once_after_lunch_and_only_without_a_rating(svc):
    hook = Hook(svc)
    svc.generate(MONDAY)
    svc.set_status(MONDAY, "freigegeben")
    hook.sent.clear()
    assert svc.rating_tick(datetime(2026, 11, 16, 12, 30)) is False  # before 13:00
    assert svc.rating_tick(datetime(2026, 11, 16, 13, 5)) is True
    assert hook.sent[0]["art"] == "bewertung" and hook.sent[0]["datum"] == "2026-11-16"
    assert svc.rating_tick(datetime(2026, 11, 16, 14, 0)) is False  # once a day
    dish = meals(svc.store.plan(MONDAY))[DAY[1]]
    svc.rate(dish.recipe_uid, DAY[1], "gut")
    assert svc.rating_tick(datetime(2026, 11, 17, 13, 5)) is False  # already rated


def test_messages_are_tried_again_when_home_assistant_is_away(svc):
    hook = Hook(svc)
    svc.generate(MONDAY, today=MONDAY)
    svc.set_status(MONDAY, "freigegeben")
    svc._post_webhook = lambda payload: False
    assert svc.rating_tick(datetime(2026, 11, 16, 13, 0)) is False
    assert svc.draft_tick(datetime(2026, 11, 20, 17, 0)) is False
    plan = svc.store.plan(NEXT)
    assert plan is not None  # the draft is there, only the message is owed
    svc._post_webhook = lambda payload: hook.sent.append(payload) or True
    hook.sent.clear()
    assert svc.rating_tick(datetime(2026, 11, 16, 13, 1)) is True
    assert svc.draft_tick(datetime(2026, 11, 20, 17, 1)) is True
    assert [p["art"] for p in hook.sent] == ["bewertung", "entwurf"]
    assert svc.store.plan(NEXT).meals == plan.meals
    assert svc.draft_tick(datetime(2026, 11, 20, 17, 2)) is False


def test_wie_wars_also_for_drafts_but_not_for_free_days_and_leftovers(svc):
    hook = Hook(svc)
    svc.generate(MONDAY)
    assert svc.rating_tick(datetime(2026, 11, 16, 13, 5)) is True  # nobody approved it, eaten all the same
    hook.sent.clear()
    svc.set_status(MONDAY, "freigegeben")
    svc.set_leftovers(DAY[1], True)
    svc.set_day_free(DAY[3], "Urlaub")
    assert svc.rating_tick(datetime(2026, 11, 18, 13, 5)) is False
    assert svc.rating_tick(datetime(2026, 11, 19, 13, 5)) is False
    assert not [p for p in hook.sent if p.get("art") == "bewertung"]


def test_answer_from_the_notification_rates_what_was_eaten(svc):
    svc.generate(MONDAY)
    svc.set_status(MONDAY, "freigegeben")
    svc.log_cooked(DAY[0], "h2", today=DAY[0])
    client = TestClient(create_app(svc, auto_sync=False))
    r = client.post("/api/bewertung", json={"datum": DAY[0].isoformat(), "urteil": "gut", "von": "Julia"})
    assert r.json() == {"ok": True, "gericht": "Lauch-Hähnchen"}
    assert svc.store.ratings()[0]["uid"] == "h2" and svc.store.feedback()["h2"] == "ok"
    assert client.post("/api/bewertung", json={"datum": "2026-11-21", "urteil": "gut"}).status_code == 404
    assert client.post("/api/bewertung", json={"datum": DAY[1].isoformat(), "urteil": "super"}).status_code == 400


def test_draft_for_next_week_comes_by_itself_and_is_never_approved(svc):
    hook = Hook(svc)
    assert svc.draft_tick(datetime(2026, 11, 20, 16, 0)) is False  # Friday before 17:00
    assert svc.draft_tick(datetime(2026, 11, 20, 17, 0)) is True
    plan = svc.store.plan(NEXT)
    assert plan.status == "entwurf" and hook.sent[-1]["art"] == "entwurf" and hook.sent[-1]["woche"] == "2026-11-23"
    assert "Mo " in hook.sent[-1]["nachricht"]
    assert svc.draft_tick(datetime(2026, 11, 21, 9, 0)) is False  # once per week
    assert svc.store.plan(NEXT).meals == plan.meals


def test_draft_tick_keeps_an_existing_plan_and_catches_up_after_downtime(svc):
    hook = Hook(svc)
    mine = svc.generate(NEXT)
    hook.sent.clear()
    assert svc.draft_tick(datetime(2026, 11, 21, 8, 0)) is True  # server was down on Friday
    assert svc.store.plan(NEXT).meals == mine.meals and len(hook.sent) == 1


def test_reminder_when_next_week_still_waits_for_approval(svc):
    hook = Hook(svc)
    svc.generate(NEXT)
    hook.sent.clear()
    assert svc.approve_tick(datetime(2026, 11, 22, 17, 0)) is False  # Sunday before 18:00
    assert svc.approve_tick(datetime(2026, 11, 22, 18, 0)) is True
    assert "noch nicht freigegeben" in hook.sent[0]["nachricht"]
    assert svc.approve_tick(datetime(2026, 11, 22, 19, 0)) is False


def test_no_reminder_for_an_approved_week_and_approval_from_the_notification(svc):
    hook = Hook(svc)
    svc.generate(NEXT)
    client = TestClient(create_app(svc, auto_sync=False))
    hook.sent.clear()
    r = client.post("/api/plaene/freigeben", json={"woche": "2026-11-23", "von": "David"})
    assert r.json()["status"] == "freigegeben"
    assert not hook.sent  # no "… hat freigegeben" to everyone: the tap clears the notification
    assert svc.approve_tick(datetime(2026, 11, 22, 18, 0)) is False and not hook.sent
    assert client.post("/api/plaene/freigeben", json={"woche": "2026-12-07"}).status_code == 404


def test_message_times_come_from_the_config():
    cfg = parse_config({"erinnerung": {"bewertung": "", "entwurf": "sa 9:30", "freigabe": ""}})
    assert cfg.rating_time == "" and cfg.draft_time == (5, "09:30") and cfg.approve_time is None
    assert parse_config({}).draft_time == (4, "17:00")
    with pytest.raises(ValueError):
        parse_config({"erinnerung": {"entwurf": "fr"}})
    assert parse_config({"erinnerung": {"uhrzeit": "7:30"}}).reminder_time == "07:30"  # compared as text, read by ICS
    with pytest.raises(ValueError):
        parse_config({"erinnerung": {"uhrzeit": "25:00"}})


# Wunschliste ------------------------------------------------------------------------


def test_a_wish_lands_on_its_theme_day_in_the_next_draft(svc):
    assert "nächsten Wochenentwurf" in svc.add_wish("h2", today=DAY[2])
    assert [r.uid for r in svc.wishes()] == ["h2"]
    plan = meals(svc.generate(NEXT, today=DAY[2]))
    monday = plan[NEXT]
    assert monday.recipe_uid == "h2" and monday.chosen and monday.reason == "Gewünscht"
    assert svc.wishes() == []
    assert meals(svc.generate(NEXT, today=DAY[2]))[NEXT].recipe_uid == "h2"  # stays when rolled again


def test_a_wish_without_a_theme_takes_the_first_open_day_and_skips_free_days(svc):
    svc.store.set_skipday(NEXT, "Urlaub")
    svc.add_wish("x1", today=DAY[2])
    plan = meals(svc.generate(NEXT, today=DAY[2]))
    assert plan[NEXT].skipped and plan[NEXT + timedelta(days=1)].recipe_uid == "x1"


def test_a_wish_goes_straight_into_an_existing_draft(svc):
    svc.generate(NEXT, today=DAY[2])
    text = svc.add_wish("h2", today=DAY[2])
    assert "steht jetzt am Montag" in text and svc.wishes() == []
    assert meals(svc.store.plan(NEXT))[NEXT].recipe_uid == "h2"
    assert "steht schon am Montag" in svc.add_wish("h2", today=DAY[2])


def test_a_wish_waits_when_next_week_is_approved_and_is_not_used_for_the_running_week(svc):
    svc.generate(NEXT, today=DAY[2])
    svc.set_status(NEXT, "freigegeben")
    assert "schon freigegeben" in svc.add_wish("h2", today=DAY[2])
    svc.generate(MONDAY, today=DAY[2])  # the running week leaves the wish alone
    assert [r.uid for r in svc.wishes()] == ["h2"]
    later = NEXT + timedelta(weeks=1)
    assert meals(svc.generate(later, today=DAY[2]))[later].recipe_uid == "h2"


def test_undoing_the_plan_puts_a_used_wish_back(svc):
    svc.add_wish("h2", today=DAY[2])
    svc.generate(NEXT, today=DAY[2])
    assert svc.wishes() == []
    svc.undo(NEXT)
    assert svc.store.plan(NEXT) is None and [r.uid for r in svc.wishes()] == ["h2"]


def test_no_wish_for_a_dish_marked_nie_wieder(svc):
    svc.rate("h2", MONDAY, "nie")
    with pytest.raises(ValueError):
        svc.add_wish("h2", today=DAY[2])


def test_wish_api_and_week_page(svc):
    client = TestClient(create_app(svc, auto_sync=False))
    r = client.post("/api/rezepte/h2/wunsch", json={"an": True})
    assert r.json()["gewuenscht"] is True
    assert "Gewünscht für den nächsten Entwurf" in client.get("/").text
    assert client.post("/api/rezepte/h2/wunsch", json={"an": False}).json()["gewuenscht"] is False
    assert client.post("/api/rezepte/gibtsnicht/wunsch", json={"an": True}).status_code == 404


# Vorschläge ---------------------------------------------------------------------------


class Answers:
    """LLM transport that answers each request with the next prepared JSON."""

    def __init__(self, answers):
        self.answers, self.prompts = list(answers), []

    def __call__(self, url, headers, body):
        self.prompts.append(json.loads(body)["messages"][1]["content"])
        answer = self.answers.pop(0)
        content = json.dumps(answer, ensure_ascii=False)
        return 200, json.dumps({"choices": [{"message": {"content": content}}]}).encode()


def with_llm(svc, answers):
    svc.store.set_meta("llm_base_url", "http://llm.invalid")
    svc.store.set_meta("llm_api_key", "k")
    svc.store.set_meta("llm_model", "m")
    svc._llm_transport = Answers(answers)
    return svc._llm_transport


def test_proposals_for_theme_and_time_are_kept_until_confirmed(svc):
    # all eight recipes lack a time, only x1 lacks a theme; nr follows the alphabet
    names = sorted(RECIPES.values(), key=lambda r: r[0].casefold())
    nr = [n[0] for n in names].index("Gemüsepfanne") + 1
    llm = with_llm(svc, [{"rezepte": [{"nr": nr, "thema": "eier/quark", "minuten": 25}, {"nr": 99, "minuten": 5}]}])
    assert svc.generate_proposals() == 2
    assert "Zucchini" in llm.prompts[0] and "Mögliche Themen" in llm.prompts[0]
    assert svc.open_proposals() == [{"uid": "x1", "name": "Gemüsepfanne", "thema": "Eier/Quark", "minuten": 25}]
    svc.answer_proposal("x1", "zeit", True)
    assert svc.store.cooktimes() == {"x1": 25}
    assert next(r for r in svc.planning_recipes() if r.uid == "x1").total_time == "25 Min."
    svc.answer_proposal("x1", "thema", False)  # declined: not asked again
    assert svc.open_proposals() == []
    assert all(r.uid != "x1" for r, _, _ in svc._proposal_candidates())
    with pytest.raises(KeyError):
        svc.answer_proposal("x1", "thema", True)


def test_no_fitting_theme_is_remembered_and_a_failing_llm_is_reported(svc):
    names = [n[0] for n in sorted(RECIPES.values(), key=lambda r: r[0].casefold())]
    with_llm(svc, [{"rezepte": [{"nr": names.index("Gemüsepfanne") + 1, "thema": "", "minuten": None}]}])
    assert svc.generate_proposals() == 0
    kept = {(p["kind"], p["state"]) for p in svc.store.proposals(None)}
    assert kept == {("thema", "abgelehnt"), ("zeit", "abgelehnt")}
    assert all(r.uid != "x1" for r, _, _ in svc._proposal_candidates())  # not asked again
    svc._llm_transport = lambda *a: (500, b"kaputt")
    from tischlein.llm import LLMError

    with pytest.raises(LLMError):
        svc.generate_proposals()


def test_a_new_theme_asks_again_where_none_fitted(svc):
    names = [n[0] for n in sorted(RECIPES.values(), key=lambda r: r[0].casefold())]
    nr = names.index("Gemüsepfanne") + 1
    llm = with_llm(
        svc,
        [{"rezepte": [{"nr": nr, "thema": ""}]}, {"rezepte": [{"nr": nr, "thema": "vegetarisch"}]}],
    )
    assert svc.generate_proposals() == 0
    svc.config = replace(svc.config, extra_themes=("Vegetarisch",))
    assert any(r.uid == "x1" and theme for r, theme, _ in svc._proposal_candidates())
    assert svc.generate_proposals() == 1
    assert "Vegetarisch" in llm.prompts[1] and "zuerst" in llm.prompts[1]
    assert svc.open_proposals()[0]["thema"] == "Vegetarisch"


def test_new_recipes_get_proposals_after_the_sync_and_the_family_hears_of_it(svc):
    hook = Hook(svc)
    llm = with_llm(svc, [{"rezepte": [{"nr": 1, "thema": "Eier/Quark"}]}])
    assert svc.propose_new() == 0 and not llm.prompts  # nothing new from a sync: the backlog is not asked
    svc._remember_new_recipes({"x1"})
    assert svc.propose_new() == 1
    assert len(llm.prompts) == 1 and "Gemüsepfanne" in llm.prompts[0] and "Spaghetti" not in llm.prompts[0]
    assert hook.sent[-1]["art"] == "vorschlaege" and "1 Vorschlag" in hook.sent[-1]["nachricht"]
    assert svc.propose_new() == 0 and len(hook.sent) == 1  # asked once: quiet at the next sync
    page = TestClient(create_app(svc, auto_sync=False)).get("/").text
    assert 'class="nav-badge"' in page and "1 Vorschlag zu prüfen" in page


def test_a_theme_set_by_hand_drops_the_open_proposal(svc):
    svc.store.add_proposals([("x1", "thema", "Fisch")])
    assert svc.open_proposals()[0]["thema"] == "Fisch"
    svc.store.upsert_recipe(Recipe("x1", "Gemüsepfanne", ("Hauptspeisen", "Eier/Quark")), "x", {})
    assert svc.open_proposals() == []
    with pytest.raises(KeyError):
        svc.answer_proposal("x1", "thema", True)


def test_confirmed_time_makes_a_dish_quick(svc):
    svc.store.set_cooktime("h1", 20)
    from tischlein.planner import is_quick

    quick = {r.uid for r in svc.planning_recipes() if is_quick(r)}
    assert quick == {"h1"}


# Stöbern ------------------------------------------------------------------------------

HITS = {
    "count": 3,
    "results": [
        {
            "recipe": {
                "title": "Lauchgemüse",
                "siteUrl": "https://www.chefkoch.de/rezepte/1/Lauchgemuese.html",
                "rating": {"rating": 4.71, "numVotes": 220},
                "preparationTime": 10,
                "hasImage": True,
                "previewImageUrlTemplate": "https://img.chefkoch-cdn.de/rezepte/1/bilder/2/<format>/l.jpg",
            }
        },
        {"recipe": {"title": "Nur mit Abo", "siteUrl": "https://www.chefkoch.de/rezepte/2/Abo.html", "isPlus": True}},
        {"recipe": {"title": "Fremde Seite", "siteUrl": "https://example.org/x"}},
    ],
}


def test_browsing_chefkoch_shows_free_hits_and_what_is_already_in_paprika(svc):
    asked = []
    svc.web_get = lambda url, size, types=(): (asked.append(url), (json.dumps(HITS).encode(), "application/json"))[1]
    hits = svc.search_web("  lauch   suppe ")
    assert "query=lauch+suppe" in asked[0] and "minimumRating=4" in asked[0]
    assert [h["name"] for h in hits] == ["Lauchgemüse"]
    assert hits[0]["stars"] == 4.7 and hits[0]["minutes"] == 10 and hits[0]["uid"] == ""
    assert hits[0]["image"].endswith("/crop-360x240/l.jpg")
    source = "https://www.chefkoch.de/rezepte/1/Lauchgemuese.html?utm_source=x"
    svc.store.upsert_recipe(Recipe("w1", "Lauchgemüse", (), source_url=source), "w", {})
    assert svc.search_web("lauch")[0]["uid"] == "w1"
    assert svc.search_web("   ") == []


EATSMARTER_PAGE = """
<div class="teaser-wrapper"> <div class="teaser teaser-node-recipe">
  <picture><source srcset="https://images.eatsmarter.de/styles/300x225-webp/public/huhn-1.jpg 1x" type="image/webp" />
  <source srcset="https://images.eatsmarter.de/styles/300x225/public/huhn-1.jpg 1x" media="(min-width: 481px)" />
  <img src="https://images.eatsmarter.de/styles/mobile/public/huhn-1.jpg" alt="x" /></picture>
  <div class="premium-badge">Protein-Kick zum Mittag</div>
  <div class="title"> <a class="teaser-wrapper-link" href="/rezepte/huhn-mit-lauch" title="x" rel="follow">
    Huhn mit K&uuml;rbis &amp; Lauch </a> </div>
  <span class="rating">5</span> <div class="rating-count"> (6) </div>
  <p class="preparation">30 Min.</p><p class="preparation-wait">45 Min.</p> <p class="calories">782 kcal</p>
</div></div>
<div class="teaser-wrapper"> <div class="title">
  <a class="teaser-wrapper-link" href="/rezepte/neu-und-unbewertet">Linsentopf</a>
  </div> <span class="rating">0</span> <div class="rating-count"> (0) </div> </div>
<div class="teaser-wrapper"> <a class="teaser-wrapper-link" href="/magazin/kein-rezept">Artikel</a> </div>
"""


def test_browsing_eat_smarter_shows_lunch_dishes_also_without_votes(svc):
    asked = []
    svc.web_get = lambda url, size, types=(): (asked.append((url, types)), (EATSMARTER_PAGE.encode(), "text/html"))[1]
    hits = svc.search_web("lauch", "eatsmarter")
    assert asked[0][0].startswith("https://eatsmarter.de/suche/rezepte?ft=lauch") and "Mittagessen" in asked[0][0]
    assert asked[0][1] == ("text/html",)
    assert [h["name"] for h in hits] == ["Huhn mit Kürbis & Lauch", "Linsentopf"]
    first, second = hits
    assert first["url"] == "https://eatsmarter.de/rezepte/huhn-mit-lauch"
    assert first["image"].endswith("/300x225/public/huhn-1.jpg")
    assert (first["stars"], first["votes"], first["minutes"], first["kcal"]) == (5.0, 6, 30, 782)
    assert first["subtitle"] == "Protein-Kick zum Mittag"
    assert (second["stars"], second["votes"], second["minutes"], second["kcal"]) == (0.0, 0, None, None)
    assert second["image"] == ""

    client = TestClient(create_app(svc, auto_sync=False))
    page = client.get("/ideen?suche=lauch&quelle=eatsmarter").text
    assert "2 Mittagsgerichte" in page and "782 kcal" in page and "0,0 Sterne" not in page
    assert 'name="quelle" value="eatsmarter"' in page
    assert "/ideen?suche=lauch&amp;quelle=chefkoch" in page  # the switch repeats the search at the other site


def _cookidoo_page(key: str, until: int) -> bytes:
    props = {
        "algoliaAppId": "APP1",
        "algoliaApiKeyData": {"apiKey": key, "validUntil": until},
        "algoliaIndices": {"recipes": {"relevance": "recipes-de"}},
    }
    data = json.dumps({"props": {"pageProps": props}})
    return f'<html><script id="__NEXT_DATA__" type="application/json">{data}</script></html>'.encode()


COOKIDOO_HITS = {
    "hits": [
        {
            "id": "r285039",
            "title": "Hähnchen mit Zucchini-Möhren-Reis",
            "rating": 4.338,
            "numberOfRatings": 13046,
            "totalTime": 2700,
            "image": "https://{assethost}/image/upload/{transformation}/img/recipe/a",
        },
        {"id": "../x", "title": "Kein Rezept"},
    ]
}


def test_browsing_cookidoo_fetches_the_search_key_once_and_again_when_it_is_refused(svc):
    asked, keys, refuse = [], ["k1", "k2"], []

    def web(url, size, types=()):
        asked.append(url)
        if url == "https://cookidoo.de/search/de-DE":
            return _cookidoo_page(keys.pop(0), int(datetime.now().timestamp()) + 86400), "text/html"
        if refuse and refuse.pop():
            raise ValueError("Die Seite antwortet mit Fehler 403.")
        return json.dumps(COOKIDOO_HITS).encode(), "application/json"

    svc.web_get = web
    hits = svc.search_web("lauch", "cookidoo")
    assert asked[1].startswith("https://APP1-dsn.algolia.net/1/indexes/recipes-de?query=lauch")
    assert "x-algolia-api-key=k1" in asked[1] and "rating%3E%3D4" in asked[1]
    assert [h["name"] for h in hits] == ["Hähnchen mit Zucchini-Möhren-Reis"]
    assert hits[0]["url"] == "https://cookidoo.de/recipes/recipe/de-DE/r285039"
    assert hits[0]["image"] == "https://assets.tmecosys.com/image/upload/t_web276x230/img/recipe/a"
    assert (hits[0]["stars"], hits[0]["votes"], hits[0]["minutes"]) == (4.3, 13046, 45)

    svc.search_web("fenchel", "cookidoo")
    assert len(asked) == 3  # the key is kept
    refuse.append(True)
    assert svc.search_web("kürbis", "cookidoo") and "x-algolia-api-key=k2" in asked[-1]

    svc.web_get = lambda url, size, types=(): (b"<html>umgebaut</html>", "text/html")
    svc._cookidoo_key = None
    with pytest.raises(ValueError, match="Cookidoo antwortet gerade nicht"):
        svc.search_web("lauch", "cookidoo")


def _post(name: str, ingredients: str, slug: str = "x", steps: str = "<p>So geht´s:</p><p>Kochen.</p>") -> dict:
    return {
        "link": f"https://www.foodwithlove.de/{slug}.html",
        "title": {"rendered": name},
        "content": {"rendered": f"<p>Hallo, heute mit Lauch!</p><p>Ihr benötigt:</p><p>{ingredients}</p>{steps}"},
    }


def test_browsing_food_with_love_keeps_dishes_that_really_have_the_ingredient(svc):
    photo = "https://www.foodwithlove.de/wp-content/uploads/a"
    sizes = {"medium": {"source_url": f"{photo}-300x200.jpg"}}
    media = {"source_url": f"{photo}.jpg", "media_details": {"sizes": sizes}}
    posts = [
        _post("Nudeln mit Knoblauchbrösel", "2 Knoblauchzehen", "nudeln"),
        _post("Möhrensuppe", "1 Stange Lauch<br />\n500 g Möhren", "suppe"),
        _post("Käse-Lauch-Suppe &#038; Brot", "500 g Hackfleisch", "lauch")
        | {"_embedded": {"wp:featuredmedia": [media]}},
        _post("Lauch im September", "1 Lauch", "artikel", steps=""),  # an article, no recipe
        _post("Lauch von woanders", "1 Lauch") | {"link": "https://example.org/x"},
        {"link": None, "title": None},
    ]
    asked = []

    def web(url, size, types=()):
        asked.append((url, types))
        return json.dumps(posts).encode(), "application/json"

    svc.web_get = web
    hits = svc.search_web("lauch", "foodwithlove")
    assert asked[0][0].startswith("https://www.foodwithlove.de/wp-json/wp/v2/posts?search=lauch&")
    assert "categories=50" in asked[0][0] and asked[0][1] == ("application/json",)
    assert [h["name"] for h in hits] == ["Käse-Lauch-Suppe & Brot", "Möhrensuppe"]  # in the name first
    assert hits[0]["image"].endswith("a-300x200.jpg") and hits[1]["image"] == ""
    assert [h["name"] for h in svc.search_web("Knoblauch", "foodwithlove")] == ["Nudeln mit Knoblauchbrösel"]

    client = TestClient(create_app(svc, auto_sync=False))
    page = client.get("/ideen?suche=lauch&quelle=foodwithlove").text
    assert "nur Hauptgerichte" in page and "Sterne" not in page.split('class="browse-list">')[1].split("</ul>")[0]
    assert "kein Hauptgericht" in client.get("/ideen?suche=quitte&quelle=foodwithlove").text


@pytest.mark.parametrize(
    ("source", "cake", "dish"),
    [
        ("chefkoch", "tags=92", "minimumRating=4"),
        ("eatsmarter", "main_category_property%3AKuchen", "meals_property%3AMittagessen"),
        ("cookidoo", "facetFilters=%5B%22categories.id%3AVrkNavCategory-RPF-013%22%5D", "rating%3E%3D4"),
        ("foodwithlove", "categories=44", "categories=50"),
    ],
)
def test_browsing_cakes_asks_each_source_for_cakes_only(svc, source, cake, dish):
    asked = []
    svc._cookidoo_key = {"app": "A", "key": "k", "index": "i", "until": datetime.now().timestamp() + 9999}
    svc.web_get = lambda url, size, types=(): (asked.append(url), (b"{}", "application/json"))[1]
    svc.search_web("apfel", source, "kuchen")
    svc.search_web("apfel", source)
    assert cake in asked[0] and cake not in asked[1] and dish in asked[1]


def test_browsing_cakes_keeps_the_switch_on_every_link(svc):
    svc.web_get = lambda url, size, types=(): (json.dumps(HITS).encode(), "application/json")
    client = TestClient(create_app(svc, auto_sync=False))
    page = client.get("/ideen?suche=apfel&quelle=chefkoch&art=kuchen").text
    assert "nur Kuchen und Gebäck mit mindestens 4 Sternen" in page
    assert 'name="art" value="kuchen"' in page and "Lauchgemuese.html&amp;art=kuchen" in page
    assert "/ideen?suche=apfel&amp;quelle=cookidoo&amp;art=kuchen" in page
    assert 'name="art" value="gericht"' in client.get("/ideen?art=quatsch").text


def test_browsing_an_unknown_source_falls_back_to_chefkoch(svc):
    asked = []
    svc.web_get = lambda url, size, types=(): (asked.append(url), (json.dumps(HITS).encode(), "application/json"))[1]
    client = TestClient(create_app(svc, auto_sync=False))
    assert "Lauchgemüse" in client.get("/ideen?suche=lauch&quelle=irgendwas").text
    assert asked[0].startswith("https://api.chefkoch.de/")
    with pytest.raises(ValueError):
        svc.search_web("lauch", "irgendwas")


def test_browse_page_says_when_the_search_is_down_and_offers_the_season(svc):
    def down(url, size, types=()):
        raise ValueError("Die Seite antwortet mit Fehler 503.")

    svc.web_get = down
    client = TestClient(create_app(svc, auto_sync=False))
    page = client.get("/ideen?suche=lauch").text
    assert "antwortet gerade nicht" in page and "Rezept-Link" in page
    assert "Jetzt Saison" in client.get("/ideen").text


# Aufräumen ------------------------------------------------------------------------------


def test_review_leaves_out_weeks_in_which_nothing_was_cooked(svc):
    for d in DAY:
        svc.store.set_skipday(d - timedelta(weeks=1), "Reste vom Vortag")
    svc.generate(MONDAY - timedelta(weeks=1))
    svc.set_status(MONDAY - timedelta(weeks=1), "freigegeben")
    svc.generate(MONDAY)
    svc.set_status(MONDAY, "freigegeben")
    v = review_view(svc, DAY[2], 8)
    assert len(v["week_list"]) == 1 and v["cooked"] == 3


def test_api_plan_shows_what_was_cooked_instead(svc):
    svc.generate(MONDAY)
    svc.log_cooked(DAY[0], "h2", today=DAY[0])
    client = TestClient(create_app(svc, auto_sync=False))
    monday = client.get("/api/plan?woche=2026-11-16").json()["mahlzeiten"][0]
    assert monday["gericht"] == "Lauch-Hähnchen"


def test_navigation_has_three_areas_and_the_review_hangs_under_the_week(svc):
    svc.generate(MONDAY)
    client = TestClient(create_app(svc, auto_sync=False, today=lambda: MONDAY))
    page = client.get("/?woche=2026-11-16").text
    tabbar = page.split('<nav class="tabbar"')[1]
    assert "Einkauf" in tabbar and "Rezepte" in tabbar and "Ideen" not in tabbar and "Rückblick" not in tabbar
    assert 'href="/rueckblick"' in page.split('<nav class="tabbar"')[0]
    assert "Essen noch da" in page and "Reste vom Vortag" not in page  # leftovers have their own Reste-Tag


def test_days_move_only_through_the_menu_and_the_decisions_come_first(svc):
    svc.generate(NEXT, today=DAY[2])
    client = TestClient(create_app(svc, auto_sync=False, today=lambda: DAY[2]))
    page = client.get("/?woche=2026-11-23").text
    monday = page.split('id="tag-2026-11-23"')[1].split("</article>")[0]
    assert "day-grip" not in page and "ziehen.js" not in page  # no dragging: it happened by accident
    # another dish, no lunch and the menu come before the portions; the menu starts with Verschieben
    assert (
        monday.index('title="Anderes Gericht"')
        < monday.index('title="Kein Mittagessen"')
        < monday.index("Mehr</summary>")
        < monday.index('class="portions')
    )
    menu = monday.split("Mehr</summary>")[1]
    assert menu.index("Verschieben auf") < menu.index("Rezept wählen") and "Anderes Gericht" not in menu
    foot = page.split('class="week-foot"')[1]
    assert foot.index("Woche freigeben") < foot.index("Einkaufsliste") < foot.index("Woche neu planen")


def test_shopping_shows_the_day_also_for_a_dish_with_a_comma_in_its_name():
    dishes = [
        {"name": "Spinat, Spiegelei und Salzkartoffeln", "day": "Montag"},
        {"name": "Spinat", "day": "Mittwoch"},
        {"name": "Zwiebelkuchen", "day": "Freitag"},
    ]
    assert dish_days("Spinat, Spiegelei Und Salzkartoffeln", dishes) == ["Mo"]
    assert dish_days("Zwiebelkuchen, Spinat, Spiegelei und Salzkartoffeln", dishes) == ["Mo", "Fr"]
    assert dish_days("Spinat", dishes) == ["Mi"]
    # a dish that is no longer planned shows no day instead of its long name
    assert dish_days("Gulasch", dishes) == []
