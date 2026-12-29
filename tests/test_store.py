from datetime import date

from tischlein.models import Meal, Recipe, WeekPlan
from tischlein.store import Store

MONDAY = date(2026, 11, 16)


def test_recipes_roundtrip_and_reimport_replaces():
    s = Store(":memory:")
    s.replace_recipes([Recipe("a", "Bowl", ("Hähnchen", "Kinder-OK"), 4)])
    assert s.recipes() == [Recipe("a", "Bowl", ("Hähnchen", "Kinder-OK"), 4)]
    s.replace_recipes([Recipe("b", "Dal")])
    assert [r.uid for r in s.recipes()] == ["b"]


def test_plan_roundtrip_and_last_cooked_only_counts_approved():
    s = Store(":memory:")
    meal = Meal(MONDAY, "a", "Bowl", "Hähnchen", True, "Hinweis")
    s.save_plan(WeekPlan(MONDAY, "entwurf", [meal]))
    assert s.plan(MONDAY) == WeekPlan(MONDAY, "entwurf", [meal])
    assert s.last_cooked(date(2027, 1, 1)) == {}

    s.save_plan(WeekPlan(MONDAY, "freigegeben", [meal]))
    assert s.last_cooked(date(2027, 1, 1)) == {"a": MONDAY}
    assert s.last_cooked(MONDAY) == {}
    assert [p.week_start for p in s.approved_plans()] == [MONDAY]


def test_feedback_upserts():
    s = Store(":memory:")
    s.set_feedback("a", "ok")
    s.set_feedback("a", "nein")
    assert s.feedback() == {"a": "nein"}


def test_store_is_safe_under_concurrent_reads(tmp_path):
    import threading

    s = Store(tmp_path / "t.db")
    s.replace_recipes([Recipe(f"u{i}", f"R{i}") for i in range(50)])
    for i in range(50):
        s.set_raw_recipe(f"u{i}", "h", {"uid": f"u{i}", "n": i})
    errors = []

    def worker():
        try:
            for i in range(50):
                assert s.raw_recipe(f"u{i}")[1]["n"] == i
                assert len(s.recipes()) == 50
        except Exception as e:  # noqa: BLE001 - collect anything for the assertion below
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []


def test_old_database_gets_new_columns(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.executescript(
        "CREATE TABLE plans (week_start TEXT PRIMARY KEY, status TEXT NOT NULL, updated_at TEXT NOT NULL);"
        "CREATE TABLE meals (week_start TEXT NOT NULL, day TEXT NOT NULL, recipe_uid TEXT, name TEXT NOT NULL,"
        " theme TEXT NOT NULL, is_new INTEGER NOT NULL DEFAULT 0, reason TEXT NOT NULL DEFAULT '',"
        " PRIMARY KEY (week_start, day));"
        "INSERT INTO plans VALUES ('2026-11-16', 'entwurf', 'x');"
        "INSERT INTO meals VALUES ('2026-11-16', '2026-11-16', 'a', 'Bowl', 'Hähnchen', 0, '');"
    )
    db.commit()
    db.close()
    s = Store(path)
    plan = s.plan(MONDAY)
    assert plan.meals[0].name == "Bowl" and plan.meals[0].skipped is False


def test_skipdays_ratings_shopping_roundtrip():
    s = Store(":memory:")
    s.set_skipday(MONDAY, "Urlaub")
    assert s.skipdays(MONDAY, MONDAY) == {MONDAY: "Urlaub"}
    s.remove_skipday(MONDAY)
    assert s.skipdays(MONDAY, MONDAY) == {}

    s.set_rating("a", MONDAY, "gut", "David")
    s.set_rating("a", MONDAY, "mittel", "Julia")
    s.set_rating("a", MONDAY, "schlecht", "Julia")  # the same person changes their mind, the other's stays
    assert [(r["person"], r["verdict"]) for r in s.ratings()] == [("David", "gut"), ("Julia", "schlecht")]

    s.replace_generated_shopping(MONDAY, [{"name": "Lachs", "amount": "600 g", "group": "Fisch"}])
    manual = s.add_shopping_item(MONDAY, "Kaffee")
    s.set_shopping_done(manual, True, "David")
    s.replace_generated_shopping(MONDAY, [{"name": "Hähnchen", "amount": "400 g", "group": "Fleisch"}])
    items = s.shopping(MONDAY)
    assert [(i["name"], i["manual"], i["done"]) for i in items] == [("Hähnchen", False, False), ("Kaffee", True, True)]


def test_fresh_database_is_at_alembic_head(tmp_path):
    import sqlite3

    from alembic.config import Config
    from alembic.script import ScriptDirectory

    Store(tmp_path / "neu.db")
    cfg = Config()
    cfg.set_main_option("script_location", "src/tischlein/migrations")
    head = ScriptDirectory.from_config(cfg).get_current_head()
    version = sqlite3.connect(tmp_path / "neu.db").execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert version == head


def test_open_bring_items_count_as_handed_over_after_the_upgrade(tmp_path):
    import sqlite3

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    db = tmp_path / "alt.db"
    cfg = Config()
    cfg.set_main_option("script_location", "src/tischlein/migrations")
    with create_engine(f"sqlite:///{db}").begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "0008")
    con = sqlite3.connect(db)
    with con:
        con.executemany(
            "INSERT INTO shopping (week_start, name, amount, bring, bring_menge) VALUES (?, ?, ?, ?, ?)",
            [
                ("2026-11-16", "Milch", "1 l", 1, "1 l"),
                ("2026-11-16", "Brot", "", 2, ""),
                ("2026-11-16", "Tee", "", 0, ""),
            ],
        )
        con.execute("INSERT INTO meta VALUES ('bring_gone:2026-11-16', '{}')")
    con.close()
    s = Store(db)
    assert s.bring_sent(MONDAY) == {"Milch": "1 l"}  # open in Bring; ticked off there or never sent: not
    assert s.meta("bring_gone:2026-11-16") is None
    assert [i["name"] for i in s.shopping(MONDAY)] == ["Milch", "Brot", "Tee"]


def test_people_become_family_and_ratings_stay_after_the_upgrade(tmp_path):
    import sqlite3

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    db = tmp_path / "alt.db"
    cfg = Config()
    cfg.set_main_option("script_location", "src/tischlein/migrations")

    def migrate(step, to):
        with create_engine(f"sqlite:///{db}").begin() as conn:
            cfg.attributes["connection"] = conn
            step(cfg, to)

    migrate(command.upgrade, "0009")
    con = sqlite3.connect(db)
    with con:
        con.execute("INSERT INTO meta VALUES ('personen', '{\"a@example.com\": \"Anna\"}')")
        con.execute(
            "INSERT INTO ratings (recipe_uid, day, verdict, person, at) VALUES ('a', '2026-11-16', 'gut', 'Anna', 'x')"
        )
    con.close()
    s = Store(db)
    assert [(m["name"], m["email"], m["child"]) for m in s.family()] == [("Anna", "a@example.com", False)]
    assert s.meta("personen") is None
    s.set_rating("a", MONDAY, "mittel", "Ben")
    assert sorted(r["person"] for r in s.ratings()) == ["Anna", "Ben"]
    s.db.close()

    migrate(command.downgrade, "0009")
    con = sqlite3.connect(db)
    assert con.execute("SELECT value FROM meta WHERE key = 'personen'").fetchone()[0] == '{"a@example.com": "Anna"}'
    assert con.execute("SELECT count(*) FROM ratings").fetchone()[0] == 1  # one per meal again
