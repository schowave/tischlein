"""Familie mit Kindern, Abneigungen und Allergien; eine Bewertung pro Person; erledigte Vorbereitungen."""

import json

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

RATINGS = """CREATE TABLE ratings_neu (
    recipe_uid TEXT NOT NULL,
    day TEXT NOT NULL,
    person TEXT NOT NULL DEFAULT '',
    verdict TEXT NOT NULL CHECK (verdict IN ('gut', 'mittel', 'schlecht')),
    at TEXT NOT NULL,
    PRIMARY KEY (recipe_uid, day{person}))"""


def _rebuild_ratings(person: str) -> None:
    op.execute(RATINGS.replace("{person}", person))
    # going back keeps one rating per meal, the latest
    op.execute(
        "INSERT OR REPLACE INTO ratings_neu (recipe_uid, day, person, verdict, at) "
        "SELECT recipe_uid, day, person, verdict, at FROM ratings ORDER BY at"
    )
    op.execute("DROP TABLE ratings")
    op.execute("ALTER TABLE ratings_neu RENAME TO ratings")


def upgrade() -> None:
    _rebuild_ratings(", person")
    op.execute(
        """CREATE TABLE family (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL DEFAULT '',
        email TEXT UNIQUE,
        child INTEGER NOT NULL DEFAULT 0,
        dislikes TEXT NOT NULL DEFAULT '',
        allergies TEXT NOT NULL DEFAULT '')"""
    )
    op.execute("CREATE TABLE prep_done (day TEXT NOT NULL, task TEXT NOT NULL, PRIMARY KEY (day, task))")
    conn = op.get_bind()
    row = conn.execute(sa.text("SELECT value FROM meta WHERE key = 'personen'")).fetchone()
    for email, name in (json.loads(row[0]) if row and row[0] else {}).items():
        conn.execute(sa.text("INSERT INTO family (name, email) VALUES (:n, :e)"), {"n": name, "e": email})
    op.execute("DELETE FROM meta WHERE key = 'personen'")


def downgrade() -> None:
    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT email, name FROM family WHERE email IS NOT NULL")).fetchall()
    if rows:
        value = json.dumps({e: n for e, n in rows}, ensure_ascii=False)
        conn.execute(sa.text("INSERT OR REPLACE INTO meta (key, value) VALUES ('personen', :v)"), {"v": value})
    op.execute("DROP TABLE prep_done")
    op.execute("DROP TABLE family")
    _rebuild_ratings("")
