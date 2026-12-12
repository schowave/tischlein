"""Was ist neu: the release notes of every version, read from changelog.md.

The file is the one source: the app shows it under /neu, and a release takes its notes from it
(`tischlein notizen X.Y.Z`). Only the little Markdown the notes use is understood: a heading per
version ("# 0.15.1 · 12.12.2026"), section headings ("## Neu"), bullets, **bold** and `code`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_VERSION = re.compile(r"^# (\d+\.\d+\.\d+)(?:\s*·\s*(.+))?$")
_INLINE = re.compile(r"\*\*(.+?)\*\*|`(.+?)`")


@dataclass
class Section:
    title: str  # "Neu", "Geändert"; empty for lines before the first section heading
    lines: list[str] = field(default_factory=list)  # one per bullet or paragraph, Markdown inline


@dataclass
class Release:
    version: str
    date: str
    sections: list[Section] = field(default_factory=list)
    source: str = ""  # the notes as written, for the GitHub release


def parse(text: str) -> list[Release]:
    """The versions in the order of the file (newest first); anything before the first is ignored."""
    releases: list[Release] = []
    body: list[str] = []
    for raw in text.splitlines():
        line = raw.rstrip()
        m = _VERSION.match(line)
        if m:
            if releases:
                releases[-1].source = "\n".join(body).strip()
            releases.append(Release(m.group(1), (m.group(2) or "").strip()))
            body = []
            continue
        if not releases:
            continue
        body.append(line)
        rel = releases[-1]
        if line.startswith("## "):
            rel.sections.append(Section(line[3:].strip()))
        elif line.startswith("- ") or (line and not line.startswith(" ")):
            if not rel.sections:
                rel.sections.append(Section(""))
            rel.sections[-1].lines.append(line[2:].strip() if line.startswith("- ") else line.strip())
        elif line.strip() and rel.sections and rel.sections[-1].lines:  # continuation of a bullet
            rel.sections[-1].lines[-1] += " " + line.strip()
    if releases:
        releases[-1].source = "\n".join(body).strip()
    return releases


def inline(text: str) -> list[tuple[str, str]]:
    """Split a line into ("text" | "strong" | "code", part) for the template, which escapes each part."""
    parts: list[tuple[str, str]] = []
    pos = 0
    for m in _INLINE.finditer(text):
        if m.start() > pos:
            parts.append(("text", text[pos : m.start()]))
        parts.append(("strong", m.group(1)) if m.group(1) is not None else ("code", m.group(2)))
        pos = m.end()
    if pos < len(text):
        parts.append(("text", text[pos:]))
    return parts


def notes(text: str, version: str) -> str:
    """The notes of one version as written, for `gh release create --notes`."""
    for rel in parse(text):
        if rel.version == version:
            return rel.source
    raise KeyError(f"Version {version} fehlt in changelog.md")
