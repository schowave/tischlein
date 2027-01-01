"""FastAPI app: web UI, JSON API for Home Assistant, ICS feed."""

from __future__ import annotations

import hashlib
import io
import os
import re
import secrets
import time
import zipfile
from contextlib import asynccontextmanager
from datetime import date, timedelta
from importlib.metadata import version as package_version
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import paprika
from .config import WEEKDAY_NAMES, WEEKDAYS
from .llm import LLMError
from .models import WeekPlan
from .paprika_sync import PaprikaError
from .planner import week_start_of
from .service import Tischlein, from_env
from .views import (
    FREE_REASONS,
    VERDICT_LABELS,
    changelog_view,
    choose_view,
    cook_view,
    ideas_view,
    recipe_json,
    recipes_view,
    review_view,
    settings_view,
    shopping_view,
    svc_photos,
    web_view,
    week_view,
)

HERE = Path(__file__).parent
# Set by the release build (Docker build arg); local runs show the package version.
VERSION = os.environ.get("TISCHLEIN_VERSION") or package_version("tischlein")
TEMPLATES = Jinja2Templates(directory=HERE / "templates")
INTRO_COOKIE = "tischlein_einfuehrung"  # set once the first-steps card on the week is closed
_ASSET_MARKS: dict[str, tuple[int, str]] = {}  # file name -> (changed at, mark of its content)


def asset(name: str) -> str:
    """Address of a static file with a mark of its content. An edited file gets a new address, so
    no browser shows an old copy, also between two releases and while developing."""
    path = HERE / "static" / name
    changed = path.stat().st_mtime_ns
    known = _ASSET_MARKS.get(name)
    if known is None or known[0] != changed:
        known = (changed, hashlib.sha256(path.read_bytes()).hexdigest()[:10])
        _ASSET_MARKS[name] = known
    return f"/static/{name}?v={known[1]}"


class ShoppingItem(BaseModel):
    name: str
    menge: str = ""


class Done(BaseModel):
    erledigt: bool


class BringLists(BaseModel):
    listen: list[dict]


class PrepIn(BaseModel):
    datum: date
    aufgabe: str
    erledigt: bool = True


class WebAccept(BaseModel):
    url: str
    kategorien: list[str] = []
    tag: date | None = None


class Restore(BaseModel):
    eintraege: list[dict] = []


class RatingIn(BaseModel):
    datum: date
    urteil: str
    von: str = ""


class NotCookedIn(BaseModel):
    datum: date
    von: str = ""


class ApproveIn(BaseModel):
    woche: date
    von: str = ""


class Wish(BaseModel):
    an: bool = True


class TagEdit(BaseModel):
    hinzufuegen: list[str] = []
    entfernen: list[str] = []


def _plan_json(service: Tischlein, plan: WeekPlan | None) -> dict:
    """A week for Home Assistant and other clients, as eaten."""
    if plan is None:
        return {"status": "kein_plan", "mahlzeiten": []}
    portions = service.week_servings(plan.week_start)
    photos = svc_photos(service)
    return {
        "woche": plan.week_start.isoformat(),
        "status": plan.status,
        "mahlzeiten": [
            {
                "datum": m.day.isoformat(),
                "wochentag": WEEKDAY_NAMES[m.day.weekday()],
                "gericht": m.name,
                "thema": m.theme,
                "neu": m.is_new,
                "hinweis": m.reason,
                "rezept_uid": m.recipe_uid,
                "frei": m.skipped,
                "reste": m.leftovers,
                "von_hand": m.chosen,
                "nachgetragen": m.logged,
                "portionen": portions[m.day]["servings"] if m.day in portions and not m.logged else None,
                "bild": photo_path(m.recipe_uid) if m.recipe_uid in photos else None,
                "link": f"/kochen/{m.day.isoformat()}" if m.recipe_uid and not m.skipped else None,
            }
            for m in plan.meals
        ],
    }


def photo_path(uid: str) -> str:
    return f"/bilder/{quote(uid)}.jpg"


def schedule_from_form(form) -> dict:
    """The settings form of the weekly schedule in the shape of tischlein.toml."""

    def text(key: str) -> str:
        return str(form.get(key, "")).strip()

    def weekly(key: str) -> str:
        return f"{text(key + '_tag')} {text(key)}" if text(key + "_tag") and text(key) else ""

    def number(key: str, label: str) -> int:
        try:
            return int(text(key))
        except ValueError:
            raise ValueError(f"{label}: Bitte eine Zahl eintragen.") from None

    return {
        "tage": [{"tag": d, "thema": text(f"thema_{d}")} for d in WEEKDAYS if text(f"thema_{d}")],
        "plan": {
            "weitere_themen": Tischlein.words(text("weitere_themen")),
            "neu_slot": text("neu_slot"),
            "cooldown_wochen": number("cooldown", "Pause"),
            "portionen": number("portionen", "Portionen"),
        },
        "einkauf": {"vorrat": Tischlein.words(text("vorrat"))},
        "erinnerung": {
            "uhrzeit": text("uhrzeit"),
            "morgens": text("morgens"),
            "bewertung": text("bewertung"),
            "entwurf": weekly("entwurf"),
            "freigabe": weekly("freigabe"),
        },
    }


def create_app(service: Tischlein | None = None, auto_sync: bool | None = None, today=date.today) -> FastAPI:
    """`today`: the clock of the pages (tests fix it, so a week in the past stays the current one)."""
    if auto_sync is None:
        auto_sync = service is None  # the real server checks Paprika by itself, tests do not
    if service is None:
        service = from_env()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if auto_sync:
            service.start_auto_sync()
        yield
        service.stop_auto_sync()

    app = FastAPI(title="Tischlein", lifespan=lifespan)
    app.state.service = service
    TEMPLATES.env.globals["version"] = VERSION
    TEMPLATES.env.globals["asset"] = asset
    TEMPLATES.env.globals["verdict_labels"] = VERDICT_LABELS  # one wording for ratings on every page
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")

    def week(which: str) -> date:
        try:
            return service.resolve_week(which)
        except ValueError:
            raise HTTPException(400, "Woche: 'aktuell', 'naechste' oder ein Datum (JJJJ-MM-TT)") from None

    def guard(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    def to_day(woche: str | None, day: date, note: bool = False) -> RedirectResponse:
        r = back(woche, week_start_of(day) if note else None)
        r.headers["location"] += f"#tag-{day.isoformat()}"
        return r

    # Web UI ----------------------------------------------------------------

    def render(request: Request, template: str, ctx: dict):
        email = request.headers.get("cf-access-authenticated-user-email")
        person = service.person_name(email) if email else ""
        # open proposals (theme, time): a number at Rezepte, so the family knows there is something to check
        ctx = {"proposal_count": service.proposal_count(), **ctx}
        return TEMPLATES.TemplateResponse(request, template, {**ctx, "person": person})

    def wants_page(request: Request) -> bool:
        """A browser opening a page; scripts, stay.js and Home Assistant ask for "*/*" or JSON."""
        return "text/html" in request.headers.get("accept", "") and not request.url.path.startswith("/api/")

    def error_page(request: Request, status: int, text: str):
        page = render(request, "fehler.html", {"status": status, "text": text, "nav": ""})
        page.status_code = status
        return page

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        if not wants_page(request):
            return await http_exception_handler(request, exc)
        known = {"Not Found": "Diese Seite gibt es nicht.", "Method Not Allowed": "Diese Seite gibt es so nicht."}
        return error_page(request, exc.status_code, known.get(str(exc.detail), str(exc.detail)))

    @app.exception_handler(RequestValidationError)
    async def input_error(request: Request, exc: RequestValidationError):
        if not wants_page(request):
            return await request_validation_exception_handler(request, exc)
        return error_page(request, 422, "In der Adresse oder im Formular stimmt etwas nicht.")

    def person_of(request: Request) -> str:
        email = request.headers.get("cf-access-authenticated-user-email")
        return service.person_name(email) if email else ""

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request, woche: str | None = None, meldung: str = "", gelernt: str = ""):
        v = week_view(service, woche, today(), toast=meldung, learned=gelernt)
        ctx = {"v": v, "nav": "woche", "free_reasons": FREE_REASONS, "intro": INTRO_COOKIE not in request.cookies}
        return render(request, "woche.html", ctx)

    @app.post("/einfuehrung/schliessen")
    def intro_close(woche: str | None = Form(None)):
        r = back(woche)
        r.set_cookie(INTRO_COOKIE, "1", max_age=400 * 86400, httponly=True, samesite="lax")
        return r

    @app.get("/hilfe", response_class=HTMLResponse)
    def help_page(request: Request):
        return render(request, "hilfe.html", {"c": service.config, "nav": "einstellungen"})

    @app.get("/rezepte", response_class=HTMLResponse)
    def recipes_page(request: Request, hinweis: str | None = None):
        v = recipes_view(service)
        return render(request, "rezepte.html", {"v": v, "nav": "rezepte", "hinweis": hinweis})

    @app.post("/vorschlaege/{uid}/{kind}")
    def proposal_answer(uid: str, kind: str, annehmen: int = Form(...)):
        if kind not in ("thema", "zeit"):
            raise HTTPException(404, "Unbekannter Vorschlag")
        try:
            service.answer_proposal(uid, kind, bool(annehmen))
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except (PaprikaError, RuntimeError) as e:
            raise HTTPException(502, str(e)) from e
        return RedirectResponse("/rezepte#vorschlaege", status_code=303)

    @app.post("/api/vorschlaege/start")
    def api_proposals_start():
        try:
            return service.start_proposals()
        except LLMError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/vorschlaege/alle")
    def api_proposals_accept_all():
        try:
            return service.start_accept_proposals()
        except PaprikaError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/vorschlaege/status")
    def api_proposals_status():
        return service.proposals_status()

    @app.post("/api/rezepte/{uid}/wunsch")
    def api_wish(uid: str, body: Wish | None = None):
        if body is not None and not body.an:
            service.remove_wish(uid)
            return {"gewuenscht": False, "meldung": "Von der Wunschliste genommen."}
        text = guard(service.add_wish, uid)
        return {"gewuenscht": uid in service.store.wishes(), "meldung": text}

    @app.post("/wunsch/{uid}/entfernen")
    def wish_remove(uid: str, woche: str | None = Form(None)):
        service.remove_wish(uid)
        return back(woche)

    @app.post("/rezepte/{uid}/kinder-ok-zurueck")
    def kid_ok_undo(uid: str, woche: str | None = Form(None)):
        guard(service.unlearn_kid_ok, uid)
        return back(woche)

    def settings_page(request: Request, **extra):
        v = settings_view(service, base_of(request))
        return render(request, "einstellungen.html", {"v": v, "nav": "einstellungen", **extra})

    @app.get("/einstellungen", response_class=HTMLResponse)
    def settings(request: Request, ok: str | None = None):
        return settings_page(request, ok=ok)

    @app.post("/einstellungen/paprika", response_class=HTMLResponse)
    def settings_paprika(request: Request, email: str = Form(""), passwort: str = Form("")):
        try:
            service.connect_paprika(email, passwort)
        except (ValueError, PaprikaError) as e:
            return settings_page(request, paprika_error=str(e), email_input=email)
        service.start_sync()
        return RedirectResponse("/einstellungen?ok=paprika", status_code=303)

    @app.post("/einstellungen/llm", response_class=HTMLResponse)
    def settings_llm(request: Request, basis: str = Form(""), schluessel: str = Form(""), modell: str = Form("")):
        try:
            service.save_llm(basis, schluessel, modell)
        except (ValueError, LLMError) as e:
            return settings_page(request, llm_error=str(e), llm_input={"basis": basis, "modell": modell})
        return RedirectResponse("/einstellungen?ok=llm#llm", status_code=303)

    @app.post("/einstellungen/llm/entfernen")
    def settings_llm_clear():
        service.clear_llm()
        return RedirectResponse("/einstellungen?ok=llm-weg#llm", status_code=303)

    @app.post("/einstellungen/familie", response_class=HTMLResponse)
    def settings_member_add(request: Request, name: str = Form(""), kind: int = Form(0)):
        try:
            service.add_member(name, bool(kind))
        except ValueError as e:
            return settings_page(request, family_error=str(e))
        return RedirectResponse("/einstellungen?ok=familie#familie", status_code=303)

    @app.post("/einstellungen/familie/{member_id}", response_class=HTMLResponse)
    def settings_member(
        request: Request,
        member_id: int,
        name: str = Form(""),
        kind: int = Form(0),
        abneigungen: str = Form(""),
        allergien: str = Form(""),
    ):
        try:
            service.save_member(member_id, name, bool(kind), abneigungen, allergien)
        except KeyError as e:
            raise HTTPException(404, e.args[0]) from e
        except ValueError as e:
            return settings_page(request, family_error=str(e), family_open=member_id)
        return RedirectResponse("/einstellungen?ok=familie#familie", status_code=303)

    @app.post("/einstellungen/familie/{member_id}/entfernen")
    def settings_member_remove(member_id: int):
        service.remove_member(member_id)
        return RedirectResponse("/einstellungen?ok=familie#familie", status_code=303)

    @app.post("/einstellungen/wochenschema", response_class=HTMLResponse)
    async def settings_schedule(request: Request):
        form = await request.form()
        try:
            service.save_schedule(schedule_from_form(form))
        except ValueError as e:
            return settings_page(request, schedule_error=str(e))
        return RedirectResponse("/einstellungen?ok=wochenschema#wochenschema", status_code=303)

    @app.post("/einstellungen/wochenschema/zurueck")
    def settings_schedule_reset():
        service.reset_schedule()
        return RedirectResponse("/einstellungen?ok=wochenschema-zurueck#wochenschema", status_code=303)

    @app.post("/einstellungen/paprika-plan")
    def settings_paprika_plan(an: int = Form(0)):
        service.set_paprika_plan(bool(an))
        return RedirectResponse("/einstellungen?ok=paprika-plan#paprika-plan", status_code=303)

    @app.post("/einstellungen/bring")
    def settings_bring(liste: str = Form("")):
        try:
            service.set_bring_list(liste)
        except KeyError as e:
            raise HTTPException(400, e.args[0]) from e
        return RedirectResponse("/einstellungen?ok=bring#bring", status_code=303)

    @app.post("/einstellungen/abneigungen")
    def settings_dislikes(abneigungen: str = Form("")):
        service.save_dislikes(abneigungen)
        return RedirectResponse("/einstellungen?ok=abneigungen#abneigungen", status_code=303)

    # Week: free days and ratings ---------------------------------------------

    @app.post("/tage/{day}/frei")
    def ui_day_free(day: date, grund: str = Form(""), woche: str | None = Form(None)):
        guard(service.set_day_free, day, grund)
        return to_day(woche, day, note=True)

    @app.post("/tage/{day}/portionen")
    def ui_day_servings(
        day: date, portionen: int = Form(...), woche: str | None = Form(None), ziel: str | None = Form(None)
    ):
        try:
            service.set_servings(day, portionen)
        except KeyError as e:
            raise HTTPException(404, e.args[0]) from e
        if ziel == "kochen":
            return RedirectResponse(f"/kochen/{day.isoformat()}", status_code=303)
        r = back(woche)
        r.headers["location"] += f"#tag-{day.isoformat()}"
        return r

    @app.post("/tage/{day}/schnell")
    def ui_day_quick(day: date, an: int = Form(...), woche: str | None = Form(None)):
        guard(service.set_quick, day, bool(an))
        return to_day(woche, day, note=True)

    @app.get("/kochen/{day}", response_class=HTMLResponse)
    def cook_page(request: Request, day: date):
        try:
            v = cook_view(service, day, today())
        except KeyError as e:
            raise HTTPException(404, e.args[0]) from e
        return render(request, "kochen.html", {"v": v, "nav": "woche"})

    @app.post("/tage/{day}/kochen")
    def ui_day_cook(day: date, woche: str | None = Form(None)):
        guard(service.set_day_cooking, day)
        return to_day(woche, day, note=True)

    # Week: moving, picking, themes, leftovers, Nachträge ----------------------------

    @app.post("/tage/{day}/verschieben")
    def ui_day_move(day: date, nach: date = Form(...), woche: str | None = Form(None)):
        guard(service.move, day, nach)
        return to_day(woche, nach, note=True)

    @app.post("/tage/{day}/thema")
    def ui_day_theme(day: date, thema: str = Form(""), woche: str | None = Form(None)):
        guard(service.set_theme, day, thema or None)
        return to_day(woche, day, note=True)

    @app.post("/tage/{day}/reste")
    def ui_day_leftovers(day: date, an: int = Form(...), woche: str | None = Form(None)):
        guard(service.set_leftovers, day, bool(an))
        return to_day(woche, day, note=True)

    @app.get("/tage/{day}/rezept", response_class=HTMLResponse)
    def choose_page(request: Request, day: date, q: str = ""):
        v = choose_view(service, day, "waehlen", q, today())
        return render(request, "waehlen.html", {"v": v, "nav": "woche"})

    @app.post("/tage/{day}/rezept")
    def ui_day_choose(day: date, rezept_uid: str = Form(...), woche: str | None = Form(None)):
        guard(service.choose, day, rezept_uid)
        return to_day(woche, day, note=True)

    @app.get("/nachtrag", response_class=HTMLResponse)
    def cooked_page(request: Request, tag: date | None = None, q: str = ""):
        v = choose_view(service, tag or today(), "nachtrag", q, today())
        return render(request, "waehlen.html", {"v": v, "nav": "woche"})

    @app.post("/nachtrag")
    def ui_log_cooked(
        request: Request,
        tag: date = Form(...),
        rezept_uid: str = Form(""),
        name: str = Form(""),
        zurueck: str = Form("/"),
    ):
        guard(service.log_cooked, tag, rezept_uid or None, name, person_of(request))
        target = zurueck if zurueck.startswith("/") and not zurueck.startswith("//") else "/"
        if target.startswith("/?") or target == "/":  # back on the week: show the change with Rückgängig
            path, _, anchor = target.partition("#")
            note = f"meldung={week_start_of(tag).isoformat()}"
            target = path + ("&" if "?" in path else "?") + note + (f"#{anchor}" if anchor else "")
        return RedirectResponse(target, 303)

    @app.post("/nachtrag/{day}/entfernen")
    def ui_remove_cooked(day: date, woche: str | None = Form(None), zurueck: str = Form("")):
        guard(service.remove_cooked, day)
        if zurueck.startswith("/rueckblick"):
            return RedirectResponse(zurueck, status_code=303)
        return to_day(woche, day, note=True)

    @app.post("/nicht-gekocht")
    def ui_not_cooked(request: Request, tag: date = Form(...), woche: str | None = Form(None), zurueck: str = Form("")):
        """„Gab's nicht“ next to the ratings."""
        guard(service.set_not_cooked, tag, person_of(request), today())
        if zurueck.startswith("/rueckblick"):
            return RedirectResponse(zurueck, status_code=303)
        return to_day(woche, tag, note=True)

    @app.post("/bewertung")
    def ui_rate(
        request: Request,
        rezept_uid: str = Form(...),
        tag: date = Form(...),
        urteil: str = Form(...),
        woche: str | None = Form(None),
        fuer: int | None = Form(None),
        zurueck: str = Form(""),
    ):
        """`fuer`: the family member whose rating this is; without it whoever is signed in."""
        person = person_of(request)
        if fuer is not None:
            person = next((m["shown"] for m in service.family() if m["id"] == fuer), "")
            if not person:
                raise HTTPException(404, "Diese Person gibt es nicht mehr.")
        learned = guard(service.rate_dish, rezept_uid, tag, urteil, person)
        if zurueck.startswith("/rueckblick"):
            return RedirectResponse(zurueck, status_code=303)
        r = back(woche)
        if learned:  # say so, with a way back
            r.headers["location"] += ("&" if "?" in r.headers["location"] else "?") + f"gelernt={quote(rezept_uid)}"
        return r

    # Muss weg, preparation -----------------------------------------------------------

    @app.post("/muss-weg")
    def ui_use_up(zutat: str = Form(""), woche: str | None = Form(None)):
        guard(service.add_use_up, zutat)
        return back(woche)

    @app.post("/muss-weg/entfernen")
    def ui_use_up_remove(zutat: str = Form(...), woche: str | None = Form(None)):
        service.remove_use_up(zutat)
        return back(woche)

    @app.post("/vorbereitung")
    def ui_prep(tag: date = Form(...), aufgabe: str = Form(...), an: int = Form(1), woche: str | None = Form(None)):
        guard(service.set_prep_done, tag, aufgabe, bool(an))
        return back(woche)

    @app.post("/api/vorbereitung")
    def api_prep(body: PrepIn):
        """„Erledigt“ from the notification: ticks off a preparation (datum and aufgabe from the message)."""
        guard(service.set_prep_done, body.datum, body.aufgabe, body.erledigt)
        return {"ok": True}

    # Shopping list ---------------------------------------------------------------

    @app.get("/einkauf", response_class=HTMLResponse)
    def shopping_page(request: Request, woche: str = "aktuell", hinweis: str | None = None):
        v = shopping_view(service, week(woche), woche)
        # the page's age in the browser's unit: opened offline from the cache, einkauf.js knows it is old
        stamp = int(time.time() * 1000)
        return render(request, "einkauf.html", {"v": v, "nav": "einkauf", "hinweis": hinweis, "stamp": stamp})

    @app.post("/einkauf/{which}/erzeugen")
    def shopping_generate(which: str):
        try:
            how = service.generate_shopping(week(which))
        except KeyError as e:
            return RedirectResponse(f"/einkauf?woche={which}&hinweis={quote(str(e.args[0]))}", status_code=303)
        note = "" if how in ("llm", "einfach") else how
        return RedirectResponse(
            f"/einkauf?woche={which}" + (f"&hinweis={quote(note)}" if note else ""), status_code=303
        )

    @app.get("/api/einkauf")
    def api_shopping(woche: str = "aktuell"):
        return service.store.shopping(week(woche))

    @app.post("/api/einkauf/{which}/eintrag")
    def api_shopping_add(request: Request, which: str, body: ShoppingItem):
        if not body.name.strip():
            raise HTTPException(400, "Bitte etwas eintragen.")
        item_id = service.add_shopping_item(week(which), body.name.strip(), body.menge.strip(), person_of(request))
        return {"id": item_id}

    @app.post("/api/einkauf/{which}/alle-erledigt")
    def api_shopping_all_done(request: Request, which: str, body: Done):
        n = service.set_all_done(week(which), body.erledigt, person_of(request))
        return {"geaendert": n}

    @app.post("/api/bring/listen")
    def api_bring_lists(body: BringLists):
        """Home Assistant reports its Bring lists here (rest_command, hourly)."""
        return {"listen": service.save_bring_lists(body.listen)}

    @app.get("/api/einkauf/{which}/bring")
    def api_shopping_bring_status(which: str):
        """Handed over to Bring yet, and what changed on the list since (for the hint on the page)."""
        return service.bring_status(week(which))

    @app.post("/api/einkauf/{which}/bring")
    def api_shopping_bring(request: Request, which: str):
        """ "An Bring übergeben" / "Bring aktualisieren": only the difference to the last handover."""
        try:
            service.send_to_bring(week(which), person_of(request))
        except LookupError as e:
            raise HTTPException(409, str(e)) from e
        return service.bring_status(week(which))

    @app.post("/api/einkauf/{which}/erledigte-entfernen")
    def api_shopping_remove_done(which: str):
        removed = service.remove_done(week(which))
        return {"entfernt": len(removed), "eintraege": removed}

    @app.post("/api/einkauf/{which}/wiederherstellen")
    def api_shopping_restore(which: str, body: Restore):
        return {"wiederhergestellt": guard(service.restore_items, week(which), body.eintraege)}

    @app.post("/api/einkauf/{item_id}/erledigt")
    def api_shopping_done(request: Request, item_id: int, body: Done):
        if not service.set_item_done(item_id, body.erledigt, person_of(request)):
            raise HTTPException(404, "Eintrag nicht gefunden")
        return {"ok": True, "von": person_of(request) if body.erledigt else ""}

    @app.post("/api/einkauf/{item_id}/loeschen")
    def api_shopping_delete(item_id: int):
        return {"ok": True, "eintraege": service.delete_item(item_id)}

    # Neues finden -------------------------------------------------------------------------

    @app.get("/ideen", response_class=HTMLResponse)
    def ideas_page(request: Request, hinweis: str | None = None, suche: str = "", quelle: str = "", art: str = ""):
        if re.search(r"https?://", suche):  # a link pasted into the search: straight to its preview
            return RedirectResponse(f"/rezept-holen?text={quote(suche.strip())}", status_code=303)
        v = ideas_view(service, suche, today(), quelle, art)
        return render(request, "ideen.html", {"v": v, "nav": "ideen", "hinweis": hinweis})

    # Web-Rezepte -------------------------------------------------------------------

    @app.get("/rezept-holen", response_class=HTMLResponse)
    def web_page(request: Request, url: str = "", text: str = "", art: str = ""):
        # the iOS share sheet may hand over the shared text instead of the bare link
        v = web_view(service, url or text, art)
        return render(request, "rezept-holen.html", {"v": v, "nav": "ideen"})

    def accepted(uid: str, day: str = "", note: str = "") -> str:
        """Where Übernehmen ends: the day it was planned on, with its Rückgängig; else the recipe."""
        if day:
            return to_day("naechste", date.fromisoformat(day), note=True).headers["location"]
        return f"/rezepte?rezept={quote(uid)}" + (f"&hinweis={quote(note)}" if note else "")

    # without JavaScript: all in one request, no progress
    @app.post("/rezept-holen")
    def web_accept(url: str = Form(...), kategorien: list[str] = Form([]), tag: str = Form("")):
        try:
            day = date.fromisoformat(tag) if tag else None
            recipe = service.accept_web_recipe(url, kategorien)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except PaprikaError as e:
            raise HTTPException(502, str(e)) from e
        if day is None:
            return RedirectResponse(accepted(recipe.uid), status_code=303)
        try:
            service.plan_on(recipe.uid, day)
        except (KeyError, ValueError) as e:
            return RedirectResponse(accepted(recipe.uid, note=f"Nicht eingeplant: {e.args[0]}"), status_code=303)
        return RedirectResponse(accepted(recipe.uid, tag), status_code=303)

    @app.post("/api/rezept-holen/start")
    def api_web_accept_start(body: WebAccept):
        try:
            return service.start_web_accept(body.url, body.kategorien, body.tag)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except PaprikaError as e:
            raise HTTPException(502, str(e)) from e

    @app.get("/api/rezept-holen/status")
    def api_web_accept_status():
        state = service.web_accept_status()
        if not state.get("laeuft") and state.get("rezept"):
            state["ziel"] = accepted(state["rezept"], state.get("tag", ""), state.get("hinweis", ""))
        return state

    # Review ------------------------------------------------------------------------

    @app.get("/rueckblick", response_class=HTMLResponse)
    def review_page(request: Request, wochen: int = 8):
        v = review_view(service, today(), max(1, min(wochen, 52)))
        return render(request, "rueckblick.html", {"v": v, "nav": "woche"})

    @app.post("/einstellungen/paprika/trennen")
    def settings_paprika_disconnect():
        service.disconnect_paprika()
        return RedirectResponse("/einstellungen?ok=getrennt", status_code=303)

    @app.post("/einstellungen/kalender", response_class=HTMLResponse)
    def settings_calendar(
        request: Request,
        name: str = Form(""),
        uhrzeit: str = Form(""),
        minuten: int = Form(45),
        vorbereitung: int = Form(0),
    ):
        try:
            service.save_calendar_settings(name, uhrzeit, minuten, bool(vorbereitung))
        except ValueError as e:
            return settings_page(request, calendar_error=str(e))
        return RedirectResponse("/einstellungen?ok=kalender#kalender", status_code=303)

    @app.post("/einstellungen/kalender/neu")
    def settings_calendar_token():
        service.renew_calendar_token()
        return RedirectResponse("/einstellungen?ok=link#kalender", status_code=303)

    def back(which: str | None = None, note: date | None = None) -> RedirectResponse:
        """Back to the week; `note` (the changed week's Monday) shows that change with its Rückgängig."""
        query = [f"woche={which}"] if which in ("aktuell", "naechste") else []
        query += [f"meldung={note.isoformat()}"] if note else []
        return RedirectResponse("/" + ("?" + "&".join(query) if query else ""), status_code=303)

    @app.post("/plaene/{which}/erzeugen")
    def ui_generate(which: str):
        plan = service.store.plan(week(which))
        guard(service.generate, week(which))
        return back(which, week(which) if plan is not None else None)

    @app.post("/plaene/{which}/tauschen")
    def ui_swap(which: str, tag: date = Form(...)):
        guard(service.swap, week(which), tag)
        # through the theme: the dish stays, the day card says what next; no note about a change
        return to_day(which, tag, note=not service.swap_round_done(tag))

    @app.post("/plaene/{which}/rueckgaengig")
    def ui_undo(which: str):
        guard(service.undo, week(which))
        return back(which)

    @app.post("/plaene/{which}/status")
    def ui_status(request: Request, which: str, status: str = Form(...)):
        if status not in ("entwurf", "freigegeben"):
            raise HTTPException(400, "Status: entwurf oder freigegeben")
        guard(service.set_status, week(which), status, person_of(request))
        return back(which, week(which))

    @app.post("/plaene/{which}/paprika-plan")
    def ui_paprika_plan(which: str):
        try:
            guard(service.send_to_paprika_plan, week(which))
        except PaprikaError as e:
            raise HTTPException(409, f"Paprika hat den Plan nicht angenommen: {e}") from e
        return back(which)

    @app.post("/rueckmeldung")
    def ui_feedback(rezept_uid: str = Form(...), urteil: str = Form(...), woche: str | None = Form(None)):
        if urteil not in ("ok", "nein"):
            raise HTTPException(400, "Urteil: ok oder nein")
        service.feedback(rezept_uid, urteil)  # type: ignore[arg-type]
        return back(woche)

    @app.post("/sync")
    def ui_sync(zurueck: str = Form("/")):
        # without JavaScript: start in the background and return; the banner shows the progress
        if service.paprika is not None:
            service.start_sync()
        target = zurueck if zurueck in ("/", "/rezepte", "/einstellungen") else "/"
        return RedirectResponse(target, status_code=303)

    @app.post("/import")
    async def ui_import(datei: UploadFile):
        try:
            entries = paprika.read_export_raw(io.BytesIO(await datei.read()))
        except zipfile.BadZipFile, ValueError, KeyError:
            raise HTTPException(400, "Keine gültige .paprikarecipes-Datei") from None
        service.store.replace_recipes([r for r, _ in entries])
        # raw data gives ingredients for the recipe page and the shopping list
        service.store.replace_paprika_cache({r.uid: (raw.get("hash", ""), raw) for r, raw in entries})
        return back()

    # API -------------------------------------------------------------------

    @app.get("/api/rezepte")
    def api_recipes():
        return recipes_view(service)["data"]

    @app.get("/api/rezepte/{uid}")
    def api_recipe(uid: str):
        return guard(service.recipe_details, uid)

    @app.get("/bilder/{uid}.jpg")
    def photo(uid: str):
        path = service.recipe_photo(uid)
        if path is None:
            raise HTTPException(404, "Kein Bild")
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "max-age=604800"})

    @app.post("/api/rezepte/{uid}/papierkorb")
    def api_trash(uid: str):
        try:
            service.set_recipe_trashed(uid, True)
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except PaprikaError as e:
            raise HTTPException(502, str(e)) from e
        return {"ok": True}

    @app.post("/api/rezepte/{uid}/wiederherstellen")
    def api_restore(uid: str):
        try:
            r = service.set_recipe_trashed(uid, False)
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except PaprikaError as e:
            raise HTTPException(502, str(e)) from e
        return recipe_json(service, r, service.store.feedback())

    @app.post("/api/rezepte/{uid}/tags")
    def api_recipe_tags(uid: str, body: TagEdit):
        try:
            r = service.edit_recipe_tags(uid, body.hinzufuegen, body.entfernen)
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except (PaprikaError, RuntimeError) as e:
            raise HTTPException(502, str(e)) from e
        return recipe_json(service, r, service.store.feedback())

    @app.get("/api/plan")
    def api_plan(woche: str = "aktuell"):
        # as eaten: a Nachtrag replaces the planned dish of its day, as in calendar and /api/heute
        return _plan_json(service, service.eaten_plan(week(woche)))

    @app.post("/api/bewertung")
    def api_rate(body: RatingIn):
        """The answer to „Wie war's?“ from Home Assistant: rates what was eaten that day."""
        return {"ok": True, "gericht": guard(service.rate_day, body.datum, body.urteil, body.von)}

    @app.post("/api/nicht-gekocht")
    def api_not_cooked(body: NotCookedIn):
        """„Gab's nicht“ from the notification: the dish of that day does not count as cooked."""
        return {"ok": True, "gericht": guard(service.set_not_cooked, body.datum, body.von, today())}

    @app.post("/api/plaene/freigeben")
    def api_approve(body: ApproveIn):
        """„Freigeben“ from the notification: approves the draft of that week."""
        # no "… hat freigegeben" to everyone: Home Assistant clears the notification on all phones
        plan = guard(service.set_status, week_start_of(body.woche), "freigegeben", body.von, notify=False)
        return _plan_json(service, plan)

    @app.post("/api/sync/start")
    def api_sync_start():
        try:
            return service.start_sync()
        except PaprikaError as e:
            raise HTTPException(502, str(e)) from e

    @app.get("/api/sync/status")
    def api_sync_status():
        return service.sync_status()

    @app.post("/api/sync")
    def api_sync():
        try:
            return {"ok": True, "ergebnis": service.sync_paprika()}
        except PaprikaError as e:
            raise HTTPException(502, str(e)) from e

    @app.post("/api/plaene/{which}/erzeugen")
    def api_generate(which: str):
        sync_error = service.try_sync_paprika()
        try:
            body = _plan_json(service, service.generate(week(which), notify=True))
        except ValueError as e:  # approved: Home Assistant gets the plan as it stands, not an error
            body = {**_plan_json(service, service.store.plan(week(which))), "hinweis": str(e)}
        if sync_error:
            body["sync_fehler"] = sync_error
        return body

    def day_json(day: date) -> dict:
        info = service.day_info(day)
        uid = info.get("rezept_uid")
        return {**info, "bild": photo_path(uid) if uid and uid in svc_photos(service) else None}

    @app.get("/api/heute")
    def api_today():
        return day_json(today())

    @app.get("/api/morgen")
    def api_tomorrow():
        return day_json(today() + timedelta(days=1))

    def base_of(request: Request) -> str:
        return str(request.base_url).rstrip("/")

    @app.get("/kalender.ics")
    def calendar(request: Request):
        return Response(service.calendar_ics(base_of(request), today()), media_type="text/calendar; charset=utf-8")

    @app.get("/kalender/{token}.ics")
    def calendar_secret(request: Request, token: str):
        if not secrets.compare_digest(token, service.calendar_settings()["token"]):
            raise HTTPException(404, "Unbekannter Kalender-Link")
        return Response(service.calendar_ics(base_of(request), today()), media_type="text/calendar; charset=utf-8")

    @app.get("/sw.js")
    def service_worker():
        # served from the root so it may handle /einkauf; never cached itself, so updates arrive
        return FileResponse(
            HERE / "static" / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"}
        )

    @app.get("/neu", response_class=HTMLResponse)
    def whats_new(request: Request):
        return render(request, "neu.html", {"v": changelog_view(VERSION), "nav": "einstellungen"})

    @app.get("/healthz")
    def health():
        return {"ok": True, "version": VERSION}

    return app
