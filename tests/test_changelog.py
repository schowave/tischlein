import tomllib
from pathlib import Path

from tischlein import changelog
from tischlein.cli import main

ROOT = Path(__file__).parent.parent
TEXT = (ROOT / "src" / "tischlein" / "changelog.md").read_text(encoding="utf-8")

SAMPLE = """<!-- note for whoever writes the file -->

# 1.1.0 · 12.12.2026

## Neu
- **Was ist neu:** Die Änderungen stehen jetzt
  in der App, auch `tischlein notizen`.

## Geändert
- Kürzere Zeilen

# 1.0.0 · 01.12.2026

Erste Version.
- Plan für die Woche
"""


def test_every_version_with_its_sections_newest_first():
    new, first = changelog.parse(SAMPLE)
    assert (new.version, new.date, first.version) == ("1.1.0", "12.12.2026", "1.0.0")
    assert [s.title for s in new.sections] == ["Neu", "Geändert"]
    # a bullet may run over two lines
    assert new.sections[0].lines == [
        "**Was ist neu:** Die Änderungen stehen jetzt in der App, auch `tischlein notizen`."
    ]
    # notes without section headings, as the first releases have them
    assert [(s.title, s.lines) for s in first.sections] == [("", ["Erste Version.", "Plan für die Woche"])]


def test_bold_and_code_become_parts_the_template_escapes():
    assert changelog.inline("**Bring:** Liste mit `<b>` und **mehr**") == [
        ("strong", "Bring:"),
        ("text", " Liste mit "),
        ("code", "<b>"),
        ("text", " und "),
        ("strong", "mehr"),
    ]


def test_release_notes_of_one_version_as_written():
    assert changelog.notes(SAMPLE, "1.0.0") == "Erste Version.\n- Plan für die Woche"
    assert changelog.notes(SAMPLE, "1.1.0").startswith("## Neu\n- **Was ist neu:**")


def test_the_version_being_released_has_its_notes():
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    newest = changelog.parse(TEXT)[0]
    assert newest.version == version, "Neue Version: zuerst ihre Notizen oben in changelog.md eintragen"
    assert newest.sections


def test_notizen_prints_the_notes_for_the_release(capsys):
    main(["notizen", changelog.parse(TEXT)[0].version])
    assert capsys.readouterr().out.strip() == changelog.parse(TEXT)[0].source
