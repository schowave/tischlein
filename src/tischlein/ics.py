"""Render approved plans as an iCalendar feed (RFC 5545), floating local time."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from .config import PlanConfig
from .models import WeekPlan
from .prep import PrepTask


@dataclass(frozen=True)
class DayDetails:
    """What a day's entry shows besides dish and theme."""

    lines: tuple[str, ...] = ()
    url: str = ""
    tasks: tuple[PrepTask, ...] = ()  # become entries of their own


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> list[str]:
    """Fold lines longer than 75 octets."""
    out, current = [], b""
    for ch in line:
        enc = ch.encode()
        if len(current) + len(enc) > (75 if not out else 74):
            out.append(current.decode())
            current = b""
        current += enc
    out.append(current.decode())
    return [out[0]] + [" " + part for part in out[1:]]


def _event(uid: str, stamp: str, start: datetime, end: datetime, summary: str, desc: str, url: str = "") -> list[str]:
    return [
        "BEGIN:VEVENT",
        f"UID:{uid}@tischlein",
        f"DTSTAMP:{stamp}",
        f"DTSTART:{start:%Y%m%dT%H%M%S}",
        f"DTEND:{end:%Y%m%dT%H%M%S}",
        f"SUMMARY:{_escape(summary)}",
        f"DESCRIPTION:{_escape(desc)}",
        *([f"URL:{url}"] if url else []),
        "END:VEVENT",
    ]


def _clock(text: str, default: time) -> time:
    return time.fromisoformat(text) if text else default


def render(
    plans: Iterable[WeekPlan],
    config: PlanConfig,
    now: datetime | None = None,
    name: str = "Tischlein Mittagessen",
    details: Mapping[date, DayDetails] | None = None,
) -> str:
    """`details`: per day more for the description, a link and preparation as entries of their own."""
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    evening, morning = _clock(config.reminder_time, time(18)), _clock(config.morning_time, time(8))
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Tischlein//Essensplan//DE",
        "CALSCALE:GREGORIAN",
        f"X-WR-CALNAME:{_escape(name)}",
        "REFRESH-INTERVAL;VALUE=DURATION:PT6H",
    ]
    for plan in plans:
        for meal in plan.meals:
            more = (details or {}).get(meal.day, DayDetails())
            start = datetime.combine(meal.day, config.lunch_time)
            end = start + timedelta(minutes=config.lunch_minutes)
            summary = ("Neu: " if meal.is_new else "") + meal.name
            theme = f"Thema: {meal.theme}" if meal.theme else ""
            desc = "\n".join(x for x in (theme, meal.reason, *more.lines, more.url) if x)
            lines += _event(f"{meal.day.isoformat()}-mittag", stamp, start, end, summary, desc, more.url)
            for t in more.tasks:
                at = datetime.combine(meal.day - timedelta(days=t.days_before), evening if t.days_before else morning)
                uid = f"{meal.day.isoformat()}-{t.key}"
                what = f"Für {meal.name} am {meal.day:%d.%m.}"
                lines += _event(uid, stamp, at, at + timedelta(minutes=15), f"Vorbereiten: {t.text}", what, more.url)
    lines.append("END:VCALENDAR")
    return "".join(part + "\r\n" for line in lines for part in _fold(line))
