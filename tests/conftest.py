import gzip
import io
import json
import zipfile

import pytest


def make_export(recipes: list[dict]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for r in recipes:
            z.writestr(f"{r['name']}.paprikarecipe", gzip.compress(json.dumps(r).encode()))
    return buf.getvalue()


@pytest.fixture
def export_bytes() -> bytes:
    return make_export(
        [
            {
                "uid": "A1",
                "name": "Hähnchen-Bowl",
                "categories": ["Hähnchen", "Kinder-OK"],
                "rating": 5,
                "ingredients": "400 g Hähnchenbrust\n200 g Reis\nSalz",
                "photo_data": "AAAA",
            },
            {"uid": "B2", "name": "Fischstäbchen", "categories": ["Fisch", "Kinder-OK"], "rating": None},
            {"uid": "C3", "name": "Linsen-Dal", "categories": ["Hülsenfrüchte", "Neu"], "rating": 3},
        ]
    )


@pytest.fixture(autouse=True)
def shopping_right_away(monkeypatch):
    """The automatic shopping list waits a few seconds for more changes; tests collect at once."""
    from tischlein.service import Tischlein

    monkeypatch.setattr(Tischlein, "shopping_delay", None)


@pytest.fixture
def ohne_feiertage(monkeypatch):
    """For tests on "naechste" that are not about holidays: the real next week may hold one
    (21.–27.12.2026 has both Christmas days) and then shows "Doch kochen" or refuses a day."""
    monkeypatch.setattr("tischlein.service.holidays_between", lambda *_: {})
