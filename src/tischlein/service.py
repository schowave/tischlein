"""Use cases shared by web app and CLI: glue between store, planner and config."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime, timedelta
from datetime import time as dtime
from pathlib import Path

from . import allergens, ics, ingredients, proposals, season, shopping, webrecipe
from .config import WEEKDAY_NAMES, DayRule, PlanConfig, apply_schedule
from .holidays import holidays_between
from .llm import LLMClient, LLMError
from .models import Meal, Recipe, Verdict, WeekPlan, with_cooked
from .paprika import recipe_from_json
from .paprika_sync import CachedRecipe, PaprikaClient, PaprikaError
from .planner import ANY_THEME, is_lunch, is_quick, minutes, plan_week, week_start_of
from .prep import MAX_DAYS, PrepTask, prep_tasks, shows_on
from .store import Store
from .tagging import Change, apply_changes

USE_UP_DAYS = 14  # an entry of the "Muss weg" list is forgotten after two weeks: by then it is gone or bad
FAULT_AFTER = 3  # failed syncs in a row before the family hears about it
VOTE = {"gut": 1, "mittel": 0, "schlecht": -1}
OVERRIDE = "-"  # skipdays marker: cook on this holiday after all
NO_LEFTOVERS = "gabs_nicht_reste"  # meta "<this>:<day>": the dish the Reste-Tag got after „Gab's nicht“
log = logging.getLogger(__name__)


def _download(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Tischlein/0.1"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        if not resp.headers.get("Content-Type", "").startswith("image/"):
            raise OSError("keine Bilddatei")
        return resp.read()


WEB_AGENT = "Mozilla/5.0 (compatible; Tischlein)"
WEB_IMAGES = ("image/jpeg", "image/png", "image/webp")
# what "Nach Paprika übernehmen" shows while it runs, in order
WEB_ACCEPT_STEPS = ("Rezept lesen", "Foto laden", "In Paprika anlegen", "Aus Paprika zurücklesen")


class _PublicOnly(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to another public http(s) address."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_public(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _check_public(url: str) -> None:
    host = urllib.parse.urlsplit(webrecipe.check_url(url)).hostname
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(host, None)}
    except OSError as e:
        raise ValueError(f"Die Adresse {host} ist nicht erreichbar.") from e
    if not addresses or not all(webrecipe.is_public(a.split("%")[0]) for a in addresses):
        raise ValueError("Links ins eigene Netz holt Tischlein nicht.")


def _web_get(url: str, max_bytes: int, types: tuple[str, ...] = ()) -> tuple[bytes, str]:
    """GET a public web page or image: (body, content type). At most `max_bytes`, 10 s."""
    _check_public(url)
    opener = urllib.request.build_opener(_PublicOnly)
    headers = {"User-Agent": WEB_AGENT, "Accept-Language": "de-DE,de;q=0.9"}
    if types:  # some sites answer one address with a page or with data, depending on what is asked for
        headers["Accept"] = ", ".join(types)
    req = urllib.request.Request(url, headers=headers)
    try:
        with opener.open(req, timeout=10) as resp:
            kind = resp.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if types and kind not in types:
                raise ValueError(f"Unerwarteter Inhalt ({kind or 'unbekannt'}).")
            body = resp.read(max_bytes + 1)
    except urllib.error.HTTPError as e:
        raise ValueError(f"Die Seite antwortet mit Fehler {e.code}.") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise ValueError("Die Seite ist gerade nicht erreichbar.") from e
    if len(body) > max_bytes:
        raise ValueError("Die Seite ist zu groß.")
    return body, kind


def _removed_by_hand(removed: dict[str, str], item: dict) -> bool:
    """Deleted from this week's list and needed by no dish other than back then ({item_key: recipes})."""
    was_for = removed.get(shopping.item_key(item["name"]))
    if was_for is None:
        return False
    return _dish_set(item.get("recipes", "")) <= _dish_set(was_for)


def _dish_set(recipes: str) -> set[str]:
    return {d.strip() for d in recipes.split(",") if d.strip()}


def from_env() -> Tischlein:
    """Build the service from environment variables (shared by web app and CLI)."""
    from .config import load_config
    from .paprika_sync import DEFAULT_USER_AGENT

    email, password = os.environ.get("PAPRIKA_EMAIL", ""), os.environ.get("PAPRIKA_PASSWORD", "")
    paprika = (
        PaprikaClient(email, password, user_agent=os.environ.get("PAPRIKA_USER_AGENT", DEFAULT_USER_AGENT))
        if email and password
        else None
    )
    return Tischlein(
        Store(os.environ.get("TISCHLEIN_DB", "data/tischlein.db")),
        load_config(Path(os.environ.get("TISCHLEIN_CONFIG", "tischlein.toml"))),
        webhook_url=os.environ.get("HA_WEBHOOK_URL", ""),
        paprika=paprika,
        user_agent=os.environ.get("PAPRIKA_USER_AGENT", DEFAULT_USER_AGENT),
    )


class Tischlein:
    shopping_delay: float | None = 3.0  # seconds to wait for more plan changes; None = collect right away

    def __init__(
        self,
        store: Store,
        config: PlanConfig,
        webhook_url: str = "",
        rng: random.Random | None = None,
        paprika: PaprikaClient | None = None,
        user_agent: str = "Tischlein/0.1",
    ):
        self.store = store
        self.config = config
        self.webhook_url = webhook_url
        self.rng = rng or random.Random()
        self.paprika = paprika
        self.backup_dir = Path(store.path).parent if store.path != ":memory:" else None
        self._paprika_lock = threading.Lock()
        self._photo_lock = threading.Lock()
        self._sync_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._sync_state = {"laeuft": False, "phase": "", "fertig": 0, "gesamt": 0, "ergebnis": None, "fehler": None}
        self._sync_thread: threading.Thread | None = None
        self._web_accept_state: dict = {"laeuft": False}
        self._proposal_state = {"laeuft": False, "fertig": 0, "gesamt": 0, "ergebnis": None, "fehler": None}
        self._proposal_thread: threading.Thread | None = None
        self._kid_thread: threading.Thread | None = None
        self._counters_after_sync: str | None = None
        self._auto_thread: threading.Thread | None = None
        self._auto_stop = threading.Event()
        self._shopping_pending: dict[date, threading.Timer | None] = {}
        self._llm_transport = None  # tests inject a fake transport
        self.web_get = _web_get  # tests inject fake pages
        self._cookidoo_key: dict | None = None  # for Cookidoo's search index, see _search_cookidoo
        self._web_cache: dict[str, dict] = {}
        self._user_agent = user_agent

        self.file_config = config  # as in tischlein.toml; the settings may change the weekly schedule
        schedule = json.loads(store.meta("wochenschema") or "null")
        if schedule:
            try:
                self.config = apply_schedule(config, schedule)
            except ValueError, KeyError, TypeError:
                log.exception("Wochenschema aus den Einstellungen ist ungültig, es gilt tischlein.toml")

        # A login entered in the settings wins over PAPRIKA_EMAIL/PAPRIKA_PASSWORD.
        email, password = store.meta("paprika_email"), store.meta("paprika_password")
        if email and password:
            self.paprika = PaprikaClient(email, password, user_agent=user_agent)

    # Settings ----------------------------------------------------------------

    def paprika_account(self) -> dict:
        """Where the Paprika login comes from, without ever returning the password."""
        stored = self.store.meta("paprika_email")
        if stored and self.store.meta("paprika_password"):
            return {"verbunden": self.paprika is not None, "email": stored, "quelle": "einstellungen"}
        if self.paprika is not None:
            return {"verbunden": True, "email": self.paprika._email, "quelle": "umgebung"}
        return {"verbunden": False, "email": "", "quelle": None}

    def connect_paprika(self, email: str, password: str, client_factory=None) -> None:
        """Check the login against Paprika, then store it. An empty password keeps the stored one."""
        email = email.strip()
        if not password:
            if email != (self.store.meta("paprika_email") or ""):
                raise ValueError("Bitte das Passwort eingeben.")
            password = self.store.meta("paprika_password") or ""
        if not email or not password:
            raise ValueError("Bitte E-Mail und Passwort eingeben.")
        factory = client_factory or (lambda e, p: PaprikaClient(e, p, user_agent=self._user_agent))
        client = factory(email, password)
        client.login()  # raises PaprikaError with a German message
        self.store.set_meta("paprika_email", email)
        self.store.set_meta("paprika_password", password)
        self.paprika = client

    def disconnect_paprika(self) -> None:
        self.store.set_meta("paprika_email", "")
        self.store.set_meta("paprika_password", "")
        self.paprika = None

    def calendar_settings(self) -> dict:
        cfg = self.config
        token = self.store.meta("kalender_token")
        if not token:
            token = secrets.token_urlsafe(18)
            self.store.set_meta("kalender_token", token)
        return {
            "name": self.store.meta("kalender_name") or "Tischlein Mittagessen",
            "uhrzeit": self.store.meta("kalender_uhrzeit") or f"{cfg.lunch_time:%H:%M}",
            "minuten": int(self.store.meta("kalender_minuten") or cfg.lunch_minutes),
            "token": token,
            "vorbereitung": self.store.meta("kalender_vorbereitung") == "1",
        }

    def save_calendar_settings(self, name: str, uhrzeit: str, minuten: int, prep: bool = False) -> None:
        name = name.strip()[:60] or "Tischlein Mittagessen"
        try:
            hour, minute = (int(x) for x in uhrzeit.split(":"))
            dtime(hour, minute)
        except ValueError, TypeError:
            raise ValueError("Uhrzeit bitte als HH:MM angeben, z. B. 12:15.") from None
        if not 10 <= minuten <= 240:
            raise ValueError("Die Dauer muss zwischen 10 und 240 Minuten liegen.")
        self.store.set_meta("kalender_name", name)
        self.store.set_meta("kalender_uhrzeit", f"{hour:02d}:{minute:02d}")
        self.store.set_meta("kalender_minuten", str(minuten))
        self.store.set_meta("kalender_vorbereitung", "1" if prep else "")

    def renew_calendar_token(self) -> str:
        token = secrets.token_urlsafe(18)
        self.store.set_meta("kalender_token", token)
        return token

    def calendar_ics(self, base_url: str = "", today: date | None = None) -> str:
        """The feed; entries from today on link to their cooking page and say what to prepare."""
        s = self.calendar_settings()
        today = today or date.today()
        hour, minute = (int(x) for x in s["uhrzeit"].split(":"))
        cfg = replace(self.config, lunch_time=dtime(hour, minute), lunch_minutes=s["minuten"])
        plans = [self.eaten(p) for p in self.store.approved_plans()]
        details = {}
        for m in (m for p in plans for m in p.meals if m.day >= today and m.recipe_uid and not m.skipped):
            info = self.day_info(m.day)
            lines = [f"Zeit: {info['zeit']}"] if info.get("zeit") else []
            lines += [f"Allergie: {info['allergien']}"] if info.get("allergien") else []
            lines += [f"Vorbereitung: {t}" for t in info["vorbereitung"]]
            url = f"{base_url}/kochen/{m.day.isoformat()}" if base_url and not m.leftovers else ""
            tasks = tuple(t for t, done in self._prep(m) if not done) if s["vorbereitung"] else ()
            details[m.day] = ics.DayDetails(tuple(lines), url, tasks)
        return ics.render(plans, cfg, name=s["name"], details=details)

    # Weekly schedule -------------------------------------------------------------

    def save_schedule(self, data: dict) -> None:
        """The weekly schedule from the settings, in the shape of tischlein.toml. Counts from the next
        planning on; weeks already planned keep their dishes."""
        self.config = apply_schedule(self.file_config, data)
        self.store.set_meta("wochenschema", json.dumps(data, ensure_ascii=False))

    def reset_schedule(self) -> None:
        self.store.set_meta("wochenschema", "")
        self.config = self.file_config

    def schedule_changed(self) -> bool:
        return bool(self.store.meta("wochenschema"))

    # Recipes -----------------------------------------------------------------

    def categories(self) -> list[str]:
        """All category names known from Paprika plus the configured tags, sorted."""
        names = set(json.loads(self.store.meta("paprika_categories") or "[]"))
        names |= {t for r in self.store.recipes() for t in r.tags}
        names |= set(self.config.themes) | {self.config.kid_tag, self.config.new_tag}
        return sorted(names, key=str.casefold)

    def edit_recipe_tags(self, uid: str, add: list[str], remove: list[str]) -> Recipe:
        """Add/remove categories on one recipe in Paprika, then refresh it locally."""
        if self.paprika is None:
            raise PaprikaError("Paprika-Sync ist nicht eingerichtet (PAPRIKA_EMAIL/PAPRIKA_PASSWORD fehlen)")
        current = self.store.recipe(uid)
        if current is None:
            raise KeyError(f"Unbekanntes Rezept {uid}")
        add = [a.strip() for a in add if a.strip()]
        remove = [r.strip() for r in remove if r.strip()]
        backup = self.backup_dir / "paprika-backup-oberflaeche.jsonl" if self.backup_dir else None
        with self._paprika_lock:
            report = apply_changes(
                self.paprika,
                [Change(uid, current.name, tuple(add), tuple(remove))],
                execute=True,
                backup=backup,
                log=lambda _: None,
                delay=0,
            )
            if report.missing:
                raise KeyError(f"„{current.name}“ gibt es in Paprika nicht mehr")
            raw = self.paprika.recipe(uid)
            names = self.paprika.categories()
        recipe = recipe_from_json(raw, names)
        self.store.upsert_recipe(recipe, raw.get("hash", ""), raw)
        self.store.set_meta("paprika_categories", json.dumps(sorted(set(names.values())), ensure_ascii=False))
        kid, new = self.config.kid_tag.casefold(), self.config.new_tag
        if any(x.casefold() == kid for x in remove) and not recipe.has_tag(new):
            if self.store.feedback().get(uid) == "ok":  # Kinder-OK learned from a rating goes with the category
                self.store.remove_feedback(uid)
        return recipe

    # Photos and details --------------------------------------------------------

    def recipe_details(self, uid: str) -> dict:
        """Ingredients and facts for the detail view, from the raw Paprika data."""
        entry = self.store.raw_recipe(uid)
        if entry is None:
            raise KeyError(f"Unbekanntes Rezept {uid}")
        raw = entry[1]
        lines = []
        for line in (raw.get("ingredients") or "").splitlines():
            text = line.strip()
            if not text or set(text) <= set("=-*_ "):
                continue
            heading = (text.startswith("**") and text.rstrip(":").endswith("**")) or (
                text.endswith(":") and len(text) < 40
            )
            lines.append({"text": text.strip("*: ").strip() if heading else text.replace("**", ""), "kopf": heading})
        return {
            "uid": uid,
            "zutaten": lines,
            "portionen": (raw.get("servings") or "").strip(),
            "zeit": (raw.get("total_time") or raw.get("cook_time") or "").strip(),
            "quelle": raw.get("source_url") or "",
            "bild": bool(raw.get("photo_hash") or raw.get("photo")),
            "zuletzt": f"{last:%d.%m.%Y}" if (last := self.store.last_cooked(date.today()).get(uid)) else "",
            "bewertung": self.verdict([r for r in self.store.ratings() if r["uid"] == uid]) or "",
            "allergien": sorted(self.allergy_hits().get(uid, ())),
            "notizen": (raw.get("notes") or "").strip(),
            "naehrwerte": (raw.get("nutritional_info") or "").strip(),
        }

    def recipe_photo(self, uid: str, fetch: Callable[[str], bytes] | None = None) -> Path | None:
        """Path to a locally cached photo; downloads it (refreshing the signed URL if needed)."""
        if self.backup_dir is None:
            return None
        entry = self.store.raw_recipe(uid)
        if entry is None:
            return None
        raw_hash, raw = entry
        key = (raw.get("photo_hash") or raw.get("photo") or "").replace("/", "")[:16]
        if not key:  # a Web-Rezept: its photo lives only here
            web = self._web_photo_path(uid)
            return web if web and web.exists() else None
        folder = self.backup_dir / "bilder"
        path = folder / f"{uid}-{key}.jpg"
        if path.exists():
            return path
        fetch = fetch or _download
        with self._photo_lock:
            if path.exists():
                return path
            data = None
            if raw.get("photo_url"):
                try:
                    data = fetch(raw["photo_url"])
                except OSError:
                    data = None
            if data is None and self.paprika is not None:
                time.sleep(0.25)  # Paprika blocks IPs on bursts
                try:
                    fresh = self.paprika.recipe(uid)
                except PaprikaError:
                    return None
                self.store.set_raw_recipe(uid, raw_hash, fresh)
                if fresh.get("photo_url"):
                    try:
                        data = fetch(fresh["photo_url"])
                    except OSError:
                        data = None
            if not data:
                return None
            folder.mkdir(parents=True, exist_ok=True)
            for old in folder.glob(f"{uid}-*.jpg"):
                old.unlink()
            path.write_bytes(data)
            return path

    def set_recipe_trashed(self, uid: str, trashed: bool) -> Recipe | None:
        """Move a recipe into Paprika's trash (or back). Reversible in Paprika and here."""
        if self.paprika is None:
            raise PaprikaError("Paprika-Sync ist nicht eingerichtet (PAPRIKA_EMAIL/PAPRIKA_PASSWORD fehlen)")
        if self.store.raw_recipe(uid) is None:
            raise KeyError(f"Unbekanntes Rezept {uid}")
        with self._paprika_lock:
            raw = self.paprika.recipe(uid)
            if self.backup_dir:
                with (self.backup_dir / "paprika-backup-oberflaeche.jsonl").open("a", encoding="utf-8") as f:
                    f.write(json.dumps(raw, ensure_ascii=False) + "\n")
            self.paprika.update_recipe({**raw, "in_trash": trashed})
            self.paprika.notify()
            fresh = self.paprika.recipe(uid)
            names = self.paprika.categories()
        if trashed:
            self.store.set_raw_recipe(uid, fresh.get("hash", ""), fresh)
            self.store.delete_recipe(uid)
            return None
        recipe = recipe_from_json(fresh, names)
        self.store.upsert_recipe(recipe, fresh.get("hash", ""), fresh)
        return recipe

    def theme_supply(self) -> list[dict]:
        """Per protein theme: how many recipes, how many Kinder-OK, and how many rotation needs."""
        recipes = self.store.recipes()
        feedback = self.store.feedback()
        need = self.config.cooldown_weeks + 1
        day_themes = {d.theme.casefold() for d in self.config.days}
        out = []
        for theme in self.config.themes:
            themed = [r for r in recipes if r.has_tag(theme) and feedback.get(r.uid) != "nein"]
            kid = [r for r in themed if r.has_tag(self.config.kid_tag) or feedback.get(r.uid) == "ok"]
            out.append(
                {
                    "thema": theme,
                    "rezepte": len(themed),
                    "kinder_ok": len(kid),
                    "bedarf": need,
                    "hat_tag": theme.casefold() in day_themes,
                }
            )
        return out

    def sync_paprika(self, progress=None) -> str:
        """Pull recipes from Paprika's cloud. Returns a short German summary. One sync at a time."""
        if self.paprika is None:
            raise PaprikaError("Paprika-Sync ist nicht eingerichtet (PAPRIKA_EMAIL/PAPRIKA_PASSWORD fehlen)")
        with self._sync_lock:
            return self._sync(progress)

    def _sync(self, progress) -> str:
        cache = {uid: CachedRecipe(h, data) for uid, (h, data) in self.store.paprika_cache().items()}
        result = self.paprika.sync(cache, progress=progress)
        self.store.replace_paprika_cache({uid: (c.hash, c.data) for uid, c in result.cache.items()})
        before = {r.uid for r in self.store.recipes()}
        count = self.store.replace_recipes(result.recipes)
        if before:  # the very first sync brings everything: that backlog is for "Vorschläge holen"
            self._remember_new_recipes({r.uid for r in result.recipes} - before)
        if result.categories:
            self.store.set_meta("paprika_categories", json.dumps(result.categories, ensure_ascii=False))
        summary = f"{count} Rezepte, {result.fetched} geladen, {result.removed} entfernt"
        self.store.set_meta("last_sync", f"{datetime.now():%d.%m.%Y %H:%M} – {summary}")
        self.store.set_meta("last_sync_error", "")
        self._fault_over("paprika")
        return summary

    def sync_status(self) -> dict:
        with self._state_lock:
            return dict(self._sync_state)

    def start_sync(self) -> dict:
        """Run the sync in a background thread (the first full sync takes minutes) and return its state."""
        if self.paprika is None:
            raise PaprikaError("Paprika-Sync ist nicht eingerichtet (PAPRIKA_EMAIL/PAPRIKA_PASSWORD fehlen)")
        with self._state_lock:
            if self._sync_state["laeuft"]:
                return dict(self._sync_state)
            self._sync_state = {
                "laeuft": True,
                "phase": "start",
                "fertig": 0,
                "gesamt": 0,
                "ergebnis": None,
                "fehler": None,
            }
            state = dict(self._sync_state)
        self._sync_thread = threading.Thread(target=self._run_background_sync, name="paprika-sync", daemon=True)
        self._sync_thread.start()
        return state

    def _run_background_sync(self) -> None:
        def progress(phase: str, done: int, total: int) -> None:
            with self._state_lock:
                self._sync_state.update(phase=phase, fertig=done, gesamt=total)

        result: dict = {}
        try:
            result["ergebnis"] = self.sync_paprika(progress=progress)
            if self._counters_after_sync:  # remember what this sync covered, so the next check can skip
                self.store.set_meta("paprika_counters", self._counters_after_sync)
        except PaprikaError as e:
            self.store.set_meta("last_sync_error", f"{datetime.now():%d.%m.%Y %H:%M} – {e}")
            self._fault("paprika", f"Der Abgleich mit Paprika klappt nicht: {e}")
            result["fehler"] = str(e)
        except Exception as e:  # noqa: BLE001 - surface anything in the UI instead of a silent dead thread
            result["fehler"] = f"Unerwarteter Fehler: {e}"
            raise
        finally:
            self._counters_after_sync = None
            with self._state_lock:
                self._sync_state.update(laeuft=False, phase="fertig", **result)
        if "ergebnis" in result:
            self._propose_after_sync()  # new recipes: theme and time to check

    # LLM -----------------------------------------------------------------------

    def llm_settings(self) -> dict:
        return {
            "base_url": self.store.meta("llm_base_url") or "",
            "model": self.store.meta("llm_model") or "",
            "hat_schluessel": bool(self.store.meta("llm_api_key")),
            "aktiv": self.llm() is not None,
        }

    def llm(self) -> LLMClient | None:
        base, key, model = (self.store.meta(k) for k in ("llm_base_url", "llm_api_key", "llm_model"))
        if not (base and key and model):
            return None
        return LLMClient(base, key, model, **({"transport": self._llm_transport} if self._llm_transport else {}))

    def save_llm(self, base_url: str, api_key: str, model: str) -> None:
        """Test the connection with a tiny request, then store. An empty key keeps the stored one."""
        base_url, model = base_url.strip(), model.strip()
        api_key = api_key.strip() or (self.store.meta("llm_api_key") or "")
        if not (base_url and api_key and model):
            raise ValueError("Bitte Basis-URL, API-Schlüssel und Modell angeben.")
        client = LLMClient(
            base_url, api_key, model, **({"transport": self._llm_transport} if self._llm_transport else {})
        )
        answer = client.chat_json("Antworte nur mit JSON.", 'Gib {"ok": true} zurück.', temperature=0)
        if not isinstance(answer, dict):
            raise LLMError("Das Modell hat kein JSON-Objekt geliefert.")
        self.store.set_meta("llm_base_url", base_url)
        self.store.set_meta("llm_api_key", api_key)
        self.store.set_meta("llm_model", model)

    def clear_llm(self) -> None:
        for k in ("llm_base_url", "llm_api_key", "llm_model"):
            self.store.set_meta(k, "")

    # Family (signed in through Cloudflare Access, or added by hand) --------------------

    def family(self) -> list[dict]:
        """Everyone with the name to show: {"id", "name", "email", "child", "dislikes", "allergies", "shown"}."""
        return [{**m, "shown": m["name"] or m["email"]} for m in self.store.family()]

    def person_name(self, email: str | None) -> str:
        if not email:
            return ""
        known = next((m for m in self.family() if m["email"] == email), None)
        if known is None:
            self.store.add_member("", email)
            return email
        return known["shown"]

    def add_member(self, name: str, child: bool = False) -> int:
        """Someone without a login, usually a child."""
        name = name.strip()[:40]
        self._check_name(name)
        return self.store.add_member(name, child=child)

    def _check_name(self, name: str, member_id: int | None = None) -> None:
        if not name:
            raise ValueError("Bitte einen Namen eintragen.")
        if any(m["shown"].casefold() == name.casefold() and m["id"] != member_id for m in self.family()):
            raise ValueError(f"{name} gibt es schon.")

    def save_member(self, member_id: int, name: str, child: bool, dislikes: str, allergies: str) -> None:
        m = next((m for m in self.family() if m["id"] == member_id), None)
        if m is None:
            raise KeyError("Diese Person gibt es nicht mehr.")
        name = name.strip()[:40]
        if name or not m["email"]:  # someone signed in may stay without a name: the address shows
            self._check_name(name, member_id)
        new = {"id": member_id, "name": name, "child": child}
        new.update(dislikes=self._word_list(dislikes), allergies=self._word_list(allergies))
        self.store.save_member(new, m["shown"], name or m["email"])

    def remove_member(self, member_id: int) -> None:
        self.store.remove_member(member_id)

    @staticmethod
    def words(text: str) -> list[str]:
        return list(dict.fromkeys(w.strip() for w in text.replace("\n", ",").split(",") if w.strip()))

    def _word_list(self, text: str) -> str:
        return ", ".join(self.words(text))

    # Shopping list -------------------------------------------------------------

    def _planned(self, week_start: date) -> list[tuple]:
        """(meal, raw recipe, its own portions, planned portions, changed?) per cooked day of the week."""
        plan = self.store.plan(week_start)
        chosen = self.store.servings(week_start, week_start + timedelta(days=6))
        cooked = self.store.cooked(week_start, week_start + timedelta(days=6))  # already eaten: nothing to buy
        out = []
        for m in plan.meals if plan else []:
            if not m.recipe_uid or m.skipped or m.leftovers or m.day in cooked:
                continue
            entry = self.store.raw_recipe(m.recipe_uid)
            raw = entry[1] if entry else {}
            base = shopping.base_servings(raw.get("servings")) or self.config.portions  # unknown: as written
            n = chosen.get((m.day, m.recipe_uid), self.config.portions)
            out.append((m, raw, base, n, (m.day, m.recipe_uid) in chosen))
        return out

    def week_servings(self, week_start: date) -> dict[date, dict]:
        """Per cooked day: the recipe's own portions, the planned ones (the family's by default)
        and whether they were changed for that day."""
        return {m.day: {"base": b, "servings": n, "custom": c} for m, _, b, n, c in self._planned(week_start)}

    def set_servings(self, day: date, servings: int) -> int:
        """Portions for the dish cooked on `day` (1-30). Returns what is now planned."""
        plan = self.store.plan(week_start_of(day))
        meal = next((m for m in plan.meals if m.day == day and m.recipe_uid and not m.skipped), None) if plan else None
        if meal is None or meal.leftovers:
            raise KeyError(f"Am {day:%d.%m.} ist kein Gericht geplant.")
        servings = max(1, min(30, servings))
        with self._watch(week_start_of(day)):
            self.store.set_servings(day, meal.recipe_uid, None if servings == self.config.portions else servings)
        return servings

    def _week_recipes(self, week_start: date) -> list[dict]:
        return [
            {"name": m.name, "ingredients": raw.get("ingredients", ""), "factor": n / base}
            for m, raw, base, n, _ in self._planned(week_start)
            if raw
        ]

    def generate_shopping(self, week_start: date) -> str:
        """Build the week's list. Returns how: "llm", "einfach" or "einfach (LLM-Fehler: ...)"."""
        recipes = self._week_recipes(week_start)
        if not recipes:
            raise KeyError("Für diese Woche gibt es keinen Plan mit Gerichten.")
        items = shopping.collect(recipes, self.config.pantry)
        how = "einfach"
        result = []
        client = self.llm()
        if client is not None:
            try:
                answer = client.chat_json(shopping.SYSTEM, shopping.llm_prompt(items), max_tokens=16000)
                result = shopping.parse_llm(answer, shopping.recipe_numbers(items))
                how = "llm"
            except LLMError as e:
                how = f"einfach (LLM-Fehler: {e})"
        if not result:
            result = shopping.merge(items)
        removed = self.store.removed_shopping(week_start)
        result = [r for r in result if not _removed_by_hand(removed, r)]
        before = self.store.shopping(week_start)
        old = {shopping.item_key(i["name"]): i for i in before if not i["manual"]}
        for r in result:  # an ingredient still on the list keeps its tick
            prev = old.get(shopping.item_key(r["name"]))
            if prev:
                r.update(done=prev["done"], done_by=prev["done_by"])
        self.store.replace_generated_shopping(week_start, result)
        return how

    def has_shopping(self, week_start: date) -> bool:
        """Was the week's list collected (even if every collected ingredient was deleted since)?"""
        items = self.store.shopping(week_start)
        return any(not i["manual"] for i in items) or bool(self.store.removed_shopping(week_start))

    def shopping_updating(self, week_start: date) -> bool:
        return week_start in self._shopping_pending

    def _dish_key(self, week_start: date) -> list:
        """What the list depends on: each dish with its portions, not the day it is cooked."""
        return sorted((m.recipe_uid, round(n / base, 4)) for m, _, base, n, _ in self._planned(week_start))

    @contextmanager
    def _watch(self, week_start: date):
        """Collect the list again when the dishes of a collected week change."""
        before = self._dish_key(week_start)
        yield
        if self._dish_key(week_start) != before and self.has_shopping(week_start):
            self.refresh_shopping(week_start)

    def refresh_shopping(self, week_start: date) -> None:
        """Collect the list in the background, `shopping_delay` seconds after the last change, so a few
        clicks in a row call the LLM once. Ticks and own entries stay (generate_shopping)."""

        def run() -> None:
            try:
                self.generate_shopping(week_start)
            except KeyError:
                pass  # no dish left this week
            except Exception:
                log.exception("Einkaufsliste für %s nicht neu gesammelt", week_start)
            finally:
                with self._state_lock:
                    if self._shopping_pending.get(week_start) is timer:
                        del self._shopping_pending[week_start]

        timer = None
        if self.shopping_delay is None:
            self._shopping_pending[week_start] = None
            run()
            return
        with self._state_lock:
            old = self._shopping_pending.get(week_start)
            if old is not None:
                old.cancel()
            timer = threading.Timer(self.shopping_delay, run)
            timer.daemon = True
            self._shopping_pending[week_start] = timer
        timer.start()

    def _ensure_categories(self, names: list[str]) -> list[str]:
        cats = [c for c in self.paprika.categories_raw() if not c.get("deleted")]
        by_name = {c["name"].casefold(): c["uid"] for c in cats}
        order = max((c.get("order_flag") or 0 for c in cats), default=0)
        uids = []
        for name in names:
            if name.casefold() not in by_name:
                order += 1
                by_name[name.casefold()] = self.paprika.create_category(name, order)
            uids.append(by_name[name.casefold()])
        return uids

    # Web-Rezepte -----------------------------------------------------------------

    def web_categories(self) -> list[str]:
        """Categories offered in the preview: family tags first, then the themes, cake last."""
        cfg = self.config
        names = [cfg.new_tag, cfg.main_tag, cfg.kid_tag, *cfg.themes, cfg.cake_tag]
        return list(dict.fromkeys(names))

    def find_source(self, url: str) -> Recipe | None:
        """A recipe in the collection that came from this page (same link without tracking parts)."""
        key = webrecipe.normalize_url(url)
        same = (r for r in self.store.recipes() if r.source_url and webrecipe.normalize_url(r.source_url) == key)
        return next(same, None)

    def web_recipe(self, url: str) -> dict:
        """Read a recipe from a page for the preview: the page's schema.org data, else via the LLM.
        Raises ValueError with a reason the family can read."""
        url = webrecipe.check_url(webrecipe.find_url(url) or url)
        key = webrecipe.normalize_url(url)
        if key in self._web_cache:
            return self._web_cache[key]
        body, kind = self.web_get(url, 3_000_000, ("text/html", "application/xhtml+xml"))
        html = body.decode("utf-8", errors="replace")
        recipe = webrecipe.from_schema(html, url)
        if recipe is None and webrecipe.is_foodwithlove(url):
            recipe = webrecipe.foodwithlove_recipe(html, url)
        if recipe is None:
            client = self.llm()
            if client is None:
                raise ValueError("Auf dieser Seite steht kein Rezept, das Tischlein lesen kann.")
            try:
                answer = client.chat_json(webrecipe.SYSTEM, webrecipe.llm_prompt(webrecipe.page_text(html)), 0.1)
            except LLMError as e:
                raise ValueError(f"Das LLM konnte die Seite nicht lesen: {e}") from e
            recipe = webrecipe.from_llm(answer, html, url)
            if recipe is None:
                raise ValueError("Auf dieser Seite steht kein Rezept, das Tischlein lesen kann.")
        if not recipe["steps"] and webrecipe.is_cookidoo_recipe(url):
            try:  # the page leaves the steps out; without them the recipe still has its ingredients
                body, _ = self.web_get(webrecipe.clean_url(url), 1_000_000, ("application/json",))
                recipe.update(webrecipe.cookidoo_details(json.loads(body)))
            except ValueError:
                pass
        recipe["theme"] = webrecipe.suggest_theme(recipe, list(self.config.themes))
        if len(self._web_cache) > 20:
            self._web_cache.pop(next(iter(self._web_cache)))
        self._web_cache[key] = recipe
        return recipe

    def accept_web_recipe(
        self, url: str, categories: list[str], progress: Callable[[int], None] | None = None
    ) -> Recipe:
        """Übernehmen: create the Web-Rezept in Paprika with its source, the chosen categories and its
        photo (JPEG). A photo Paprika does not take (other format, upload refused) is kept locally.
        `progress` hears the index of each step in WEB_ACCEPT_STEPS as it starts."""
        step = progress or (lambda i: None)
        if self.paprika is None:
            raise PaprikaError("Paprika-Sync ist nicht eingerichtet.")
        existing = self.find_source(url)
        if existing:
            raise ValueError(f"Schon in Paprika: {existing.name}")
        step(0)
        recipe = self.web_recipe(url)
        offered = {c.casefold(): c for c in self.web_categories()}
        names = list(dict.fromkeys(offered[c.casefold()] for c in categories if c.casefold() in offered))
        uid = str(uuid.uuid4()).upper()
        photo, kind = b"", ""
        step(1)
        if recipe.get("image"):
            try:
                photo, kind = self.web_get(recipe["image"], 5_000_000, WEB_IMAGES)
            except ValueError:
                photo = b""  # no photo is fine
        step(2)
        with self._paprika_lock:
            data = webrecipe.paprika_recipe(
                recipe, uid, self._ensure_categories(names), f"{datetime.now():%Y-%m-%d %H:%M:%S}"
            )
            uploaded = False
            if photo and kind == "image/jpeg":
                try:
                    self.paprika.update_recipe(data, photo=photo)
                    uploaded = True
                except PaprikaError:
                    log.warning("Paprika hat das Foto zu %s nicht angenommen", recipe["name"])
            if not uploaded:
                self.paprika.update_recipe(data)
            step(3)
            self.paprika.notify()
            raw = self.paprika.recipe(uid)
            cat_names = self.paprika.categories()
        created = recipe_from_json(raw, cat_names)
        self.store.upsert_recipe(created, raw.get("hash", ""), raw)
        if photo and not uploaded:
            self._save_web_photo(uid, photo)
        self._web_cache.pop(webrecipe.normalize_url(url), None)
        return created

    def web_plan_days(self, today: date | None = None) -> list[dict]:
        """The planning days of next week a new Web-Rezept can go on, with what is there now."""
        today = today or date.today()
        week_start = week_start_of(today) + timedelta(weeks=1)
        skip = self.skip_map(week_start)
        plan = self.store.plan(week_start)
        days = []
        for rule in self.config.days:
            d = week_start + timedelta(days=rule.weekday)
            days.append(
                {"date": d, "weekday": WEEKDAY_NAMES[d.weekday()], "free": skip.get(d, ""), "dish": self._dish(plan, d)}
            )
        return days

    def plan_on(self, recipe_uid: str, day: date, today: date | None = None) -> str:
        """Einplanen on a day the family picked: the dish goes there as chosen by hand. A week without a
        plan gets its draft first; one Rückgängig takes back both."""
        today = today or date.today()
        r = self.store.recipe(recipe_uid)
        if r is None:
            raise KeyError(f"Rezept {recipe_uid} nicht gefunden")
        if self.store.feedback().get(recipe_uid) == "nein":
            raise ValueError(f"{r.name} ist als „nie wieder“ markiert und wird nicht geplant.")
        week_start = week_start_of(day)
        with self._undoable(week_start) as note:
            if self.store.plan(week_start) is None:
                self._generate(week_start, False, today)
            self._choose(day, recipe_uid, today)
            note["label"] = f"{r.name} am {self._wd(day)} eingeplant"
        return note["label"]

    def start_web_accept(self, url: str, categories: list[str], day: date | None = None) -> dict:
        """Übernehmen in a background thread, so the page can show each step; then, if a day was
        picked, Einplanen there. Checks what can fail at once before it starts."""
        if self.paprika is None:
            raise PaprikaError("Paprika-Sync ist nicht eingerichtet.")
        existing = self.find_source(url)
        if existing:
            raise ValueError(f"Schon in Paprika: {existing.name}")
        if day is not None and day in self.skip_map(week_start_of(day)):
            raise ValueError(f"Am {self._wd(day)} gibt es kein Mittagessen. Bitte einen anderen Tag wählen.")
        steps = [*WEB_ACCEPT_STEPS, *([f"Am {self._wd(day)} einplanen"] if day else [])]
        with self._state_lock:
            if self._web_accept_state.get("laeuft"):
                return dict(self._web_accept_state)
            self._web_accept_state = {"laeuft": True, "schritte": steps, "schritt": 0, "fehler": None}
            state = dict(self._web_accept_state)
        threading.Thread(
            target=self._run_web_accept, args=(url, categories, day), name="web-accept", daemon=True
        ).start()
        return state

    def web_accept_status(self) -> dict:
        with self._state_lock:
            return dict(self._web_accept_state)

    def _run_web_accept(self, url: str, categories: list[str], day: date | None) -> None:
        def progress(i: int) -> None:
            with self._state_lock:
                self._web_accept_state["schritt"] = i

        result: dict = {}
        try:
            recipe = self.accept_web_recipe(url, categories, progress)
            result["rezept"] = recipe.uid
            if day is not None:
                progress(len(WEB_ACCEPT_STEPS))
                try:
                    result["hinweis"] = self.plan_on(recipe.uid, day)
                    result["tag"] = day.isoformat()
                except (KeyError, ValueError) as e:
                    result["hinweis"] = f"In Paprika angelegt, aber nicht eingeplant: {e.args[0]}"
        except (ValueError, PaprikaError) as e:
            result["fehler"] = str(e)
        except Exception as e:  # noqa: BLE001 - surface anything in the UI instead of a silent dead thread
            result["fehler"] = f"Unerwarteter Fehler: {e}"
            raise
        finally:
            with self._state_lock:
                self._web_accept_state.update(laeuft=False, **result)

    def _web_photo_path(self, uid: str) -> Path | None:
        return self.backup_dir / "bilder" / f"{uid}-web.jpg" if self.backup_dir else None

    def _save_web_photo(self, uid: str, photo: bytes) -> None:
        path = self._web_photo_path(uid)
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(photo)

    def web_photo_uids(self) -> set[str]:
        folder = self.backup_dir / "bilder" if self.backup_dir else None
        if folder is None or not folder.exists():
            return set()
        return {p.name.removesuffix("-web.jpg") for p in folder.glob("*-web.jpg")}

    # Preparation and reminder --------------------------------------------------------

    def _prep(self, meal: Meal | None) -> list[tuple[PrepTask, bool]]:
        """What to prepare for a meal, and whether it is done. Leftovers are cooked already."""
        if meal is None or not meal.recipe_uid or meal.skipped or meal.leftovers:
            return []
        entry = self.store.raw_recipe(meal.recipe_uid)
        raw = entry[1] if entry else {}
        done = self.store.prep_done(meal.day)
        tasks = prep_tasks(raw.get("ingredients") or "", raw.get("directions") or "")
        return [(t, self._prep_id(meal, t.key) in done) for t in tasks]

    @staticmethod
    def _prep_id(meal: Meal, key: str) -> str:
        """Ticked off for this dish: another dish on the same day starts with everything open."""
        return f"{meal.recipe_uid}:{key}"

    def prep_due(self, today: date) -> list[dict]:
        """What belongs on today's page: preparation for today's to MAX_DAYS ahead dishes that is due.
        [{"day", "dish", "key", "text", "done"}], nearest dish first."""
        out = []
        for ahead in range(MAX_DAYS + 1):
            day = today + timedelta(days=ahead)
            plan = self.eaten_plan(week_start_of(day))
            meal = next((m for m in plan.meals if m.day == day), None) if plan else None
            for t, done in self._prep(meal):
                if shows_on(t, ahead):
                    out.append({"day": day, "dish": meal.name, "key": t.key, "text": t.text, "done": done})
        return out

    def set_prep_done(self, day: date, task: str, on: bool = True) -> None:
        plan = self.eaten_plan(week_start_of(day))
        meal = next((m for m in plan.meals if m.day == day), None) if plan else None
        if not any(t.key == task for t, _ in self._prep(meal)):
            raise KeyError("Diese Vorbereitung gibt es nicht mehr.")
        self.store.set_prep_done(day, self._prep_id(meal, task), on)

    def day_info(self, day: date, approved_only: bool = False) -> dict:
        """What is for lunch on `day`, with what is still to prepare (for Home Assistant)."""
        plan = self.eaten_plan(week_start_of(day))
        meal = next((m for m in plan.meals if m.day == day), None) if plan else None
        info = {
            "datum": day.isoformat(),
            "gericht": "nichts geplant",
            "frei": False,
            "reste": False,
            "vorbereitung": [],
            "aufgaben": [],
        }
        skip = self.skip_map(week_start_of(day))
        if day in skip and not (meal and meal.recipe_uid):
            return {**info, "gericht": "Kein Mittagessen", "frei": True, "grund": skip[day]}
        if meal is None or (approved_only and plan.status != "freigegeben"):
            return info
        if meal.skipped:
            return {**info, "gericht": "Kein Mittagessen", "frei": True, "grund": meal.reason}
        entry = self.store.raw_recipe(meal.recipe_uid) if meal.recipe_uid else None
        raw = entry[1] if entry else {}
        tasks = [t for t, done in self._prep(meal) if not done]
        return {
            **info,
            "gericht": meal.name,
            "thema": meal.theme,
            "neu": meal.is_new,
            "reste": meal.leftovers,
            "rezept_uid": meal.recipe_uid,
            "allergien": self.allergies_in(meal.recipe_uid),
            "freigegeben": plan.status == "freigegeben",
            "zeit": (raw.get("total_time") or "").strip(),
            "vorbereitung": [t.text for t in tasks],
            "aufgaben": [{"aufgabe": t.key, "text": t.text, "tage_vorher": t.days_before} for t in tasks],
        }

    def reminder_tick(self, now: datetime | None = None) -> bool:
        """Send tomorrow's dish (and its preparation) to Home Assistant once a day after reminder_time,
        plus what already has to start for a later dish."""
        now = now or datetime.now()
        if not (self.webhook_url and self.config.reminder_time):
            return False
        if f"{now:%H:%M}" < self.config.reminder_time or self.store.meta("erinnert_am") == now.date().isoformat():
            return False
        info = self.day_info(now.date() + timedelta(days=1), approved_only=True)
        tasks = self._message_tasks(info)
        text = ""
        if not info["frei"] and info["gericht"] != "nichts geplant":
            text = f"Morgen gibt's {info['gericht']}."
            if info["vorbereitung"]:
                text += " Vorbereitung: " + "; ".join(info["vorbereitung"]) + "."
        for ahead in range(2, MAX_DAYS + 1):
            later = self.day_info(now.date() + timedelta(days=ahead), approved_only=True)
            for t in self._message_tasks(later):
                if t["tage_vorher"] == ahead:  # on the day it starts, not every evening until then
                    weekday = self._wd(date.fromisoformat(later["datum"]))
                    text += f" Für {later['gericht']} am {weekday} heute schon: {t['text']}."
                    tasks.append(t)
        if not text:
            return False  # nothing to say yet: a week approved later this evening still gets its reminder
        sent = self._post_webhook({"titel": "Tischlein", "nachricht": text.strip(), "morgen": info, "aufgaben": tasks})
        return self._settle("erinnert_am", now.date().isoformat(), sent)

    @staticmethod
    def _message_tasks(info: dict) -> list[dict]:
        """The open tasks of a day as Home Assistant sends them back to /api/vorbereitung."""
        return [{"datum": info["datum"], **t} for t in info["aufgaben"]]

    def morning_tick(self, now: datetime | None = None) -> bool:
        """What has to start this morning for today's lunch (yeast dough), once after morning_time and
        only until lunch; nothing to do means no message."""
        now = now or datetime.now()
        clock, key = f"{now:%H:%M}", "morgens_erinnert"
        if not (self.webhook_url and self.config.morning_time) or clock < self.config.morning_time:
            return False
        if clock >= self.calendar_settings()["uhrzeit"] or self.store.meta(key) == now.date().isoformat():
            return False
        info = self.day_info(now.date(), approved_only=True)
        tasks = [t for t in self._message_tasks(info) if t["tage_vorher"] == 0]
        if not tasks:
            return not self._settle(key, now.date().isoformat())
        payload = {
            "titel": "Tischlein",
            "nachricht": f"Für {info['gericht']} heute Mittag: " + "; ".join(t["text"] for t in tasks) + ".",
            "art": "vorbereitung",
            "aufgaben": tasks,
        }
        return self._settle(key, now.date().isoformat(), self._post_webhook(payload))

    # Faults: the family hears about it before a Monday without a plan ---------------------

    def _fault(self, what: str, text: str, after: int = FAULT_AFTER) -> None:
        """Count a failure; from the `after`th in a row on tell Home Assistant, once until it is over."""
        key = f"stoerung:{what}"
        state = self.store.meta(key) or "0"
        if state == "gemeldet":
            return
        n = int(state) + 1
        told = False
        if n >= after and self.webhook_url:
            told = self._post_webhook({"titel": "Tischlein", "nachricht": text, "art": "stoerung", "bereich": what})
        self.store.set_meta(key, "gemeldet" if told else str(n))

    def _fault_over(self, what: str) -> None:
        if self.store.meta(f"stoerung:{what}"):
            self.store.set_meta(f"stoerung:{what}", "")

    def _settle(self, key: str, value: str, sent: bool = True) -> bool:
        """Remember that the message `key` is done for `value` (a day or a week). Not when Home
        Assistant did not take it (`sent` False): then the next tick, a minute later, tries again."""
        if sent:
            self.store.set_meta(key, value)
        return sent

    def rating_tick(self, now: datetime | None = None) -> bool:
        """„Wie war's?“ once after lunch, when today's dish has no rating yet; in a draft too, where the
        answer is what makes the dish count as cooked. Home Assistant shows
        the answers as buttons and sends the chosen one to /api/bewertung."""
        now = now or datetime.now()
        if not (self.webhook_url and self.config.rating_time) or f"{now:%H:%M}" < self.config.rating_time:
            return False
        today = now.date()
        key = "bewertung_gefragt"
        if self.store.meta(key) == today.isoformat():
            return False
        plan = self.eaten_plan(week_start_of(today))
        meal = next((m for m in plan.meals if m.day == today), None) if plan else None
        if meal is None or not meal.recipe_uid or meal.skipped or meal.leftovers:
            return False  # a Nachtrag later today may still be asked about
        if any(r["uid"] == meal.recipe_uid and r["day"] == today for r in self.store.ratings()):
            return not self._settle(key, today.isoformat())
        payload = {
            "titel": "Tischlein",
            "nachricht": f"Wie war {meal.name}?",
            "art": "bewertung",
            "datum": today.isoformat(),
            "gericht": meal.name,
        }
        return self._settle(key, today.isoformat(), self._post_webhook(payload))

    @staticmethod
    def _due(now: datetime, when: tuple[int, str] | None) -> bool:
        """Is it, within this week, at or after weekday and time `when`?"""
        return when is not None and (now.weekday(), f"{now:%H:%M}") >= when

    def _draft_message(self, plan: WeekPlan, lead: str) -> dict:
        days = ", ".join(
            f"{WEEKDAY_NAMES[m.day.weekday()][:2]} {m.name}" for m in plan.meals if m.recipe_uid and not m.skipped
        )
        return {
            "titel": "Tischlein",
            "nachricht": f"{lead} {days}." if days else lead,
            "art": "entwurf",
            "woche": plan.week_start.isoformat(),
        }

    def draft_tick(self, now: datetime | None = None) -> bool:
        """Once a week: make sure next week has a draft and tell the family (never approves by itself)."""
        now = now or datetime.now()
        if not self._due(now, self.config.draft_time):
            return False
        week_start = week_start_of(now.date()) + timedelta(weeks=1)
        key, week = "entwurf_fuer", week_start.isoformat()
        if self.store.meta(key) == week:
            return False
        plan = self.store.plan(week_start)
        if plan is None:
            self.try_sync_paprika()
            if not self.store.recipes():
                return False  # nothing to plan with yet; the next tick looks again
            plan = self._generate(week_start, today=now.date())
        if plan.status == "freigegeben" or not self.webhook_url:
            return not self._settle(key, week)
        lead = f"Entwurf für die Woche ab {week_start:%d.%m.}:"
        return self._settle(key, week, self._post_webhook(self._draft_message(plan, lead)))

    def approve_tick(self, now: datetime | None = None) -> bool:
        """Once, late in the week: remind when next week's draft still waits for approval."""
        now = now or datetime.now()
        if not (self.webhook_url and self._due(now, self.config.approve_time)):
            return False
        week_start = week_start_of(now.date()) + timedelta(weeks=1)
        key, week = "freigabe_erinnert", week_start.isoformat()
        if self.store.meta(key) == week:
            return False
        plan = self.store.plan(week_start)
        if plan is None or plan.status == "freigegeben":
            return not self._settle(key, week)
        lead = f"Die Woche ab {week_start:%d.%m.} ist noch nicht freigegeben:"
        return self._settle(key, week, self._post_webhook(self._draft_message(plan, lead)))

    def bring_lists(self) -> list[dict]:
        """Bring lists as Home Assistant last reported them: [{entity_id, name}]."""
        try:
            lists = json.loads(self.store.meta("bring_lists") or "[]")
        except ValueError:
            return []
        return [x for x in lists if isinstance(x, dict) and str(x.get("entity_id", "")).startswith("todo.")]

    def save_bring_lists(self, lists: list[dict]) -> int:
        clean = [
            {"entity_id": str(x["entity_id"]), "name": str(x.get("name") or x["entity_id"])}
            for x in lists
            if isinstance(x, dict) and str(x.get("entity_id", "")).startswith("todo.")
        ]
        self.store.set_meta("bring_lists", json.dumps(clean, ensure_ascii=False))
        return len(clean)

    def bring_list(self) -> str:
        """The chosen Bring list (entity id); empty = Home Assistant's default."""
        chosen = self.store.meta("bring_list") or ""
        return chosen if any(x["entity_id"] == chosen for x in self.bring_lists()) else ""

    def set_bring_list(self, entity_id: str) -> None:
        if entity_id and not any(x["entity_id"] == entity_id for x in self.bring_lists()):
            raise KeyError("Diese Bring-Liste kennt Home Assistant nicht.")
        self.store.set_meta("bring_list", entity_id)

    # Bring handover ------------------------------------------------------------
    #
    # Tischlein plans, Bring is where the family shops. Only Tischlein -> Bring, only on a click:
    # Tischlein remembers per week what it handed over (bring_sent) and sends just the difference to
    # the week's open items (art: bring_sync): new names, other amounts, and what left the list or
    # was ticked off here ("weg", removed in Bring). Nothing comes back from Bring.

    def _bring_wanted(self, week_start: date) -> dict[str, tuple[str, str]]:
        """The week's open items by item_key: (name, amount). Bring keeps one item per name, so the
        same thing twice (own entry and collected) becomes one, with both amounts."""
        wanted: dict[str, tuple[str, str]] = {}
        for i in self.store.shopping(week_start):
            if i["done"]:
                continue
            key = shopping.item_key(i["name"])
            if key not in wanted:
                wanted[key] = (i["name"], i["amount"])
            elif i["amount"] and i["amount"] not in wanted[key][1].split(" + "):
                name, amount = wanted[key]
                wanted[key] = (name, f"{amount} + {i['amount']}" if amount else i["amount"])
        return wanted

    def _bring_plan(self, week_start: date) -> tuple[dict, dict[str, str]]:
        """What the next handover changes and the state after it: ({neu, menge, weg}, {name: amount})."""
        sent: dict[str, tuple[str, str]] = {}
        # two names for one item_key (e.g. "Zwiebel" and "Zwiebeln" from before 0009): keep the first,
        # the others leave Bring so none stays open there untracked. A double that differs only in case
        # or spaces ("milch") is the same item in Bring: removing it would remove the kept one, so forget it.
        doubles: list[str] = []
        for n, m in self.store.bring_sent(week_start).items():
            key = shopping.item_key(n)
            if key not in sent:
                sent[key] = (n, m)
            elif n.strip().casefold() != sent[key][0].strip().casefold():
                doubles.append(n)
        wanted = self._bring_wanted(week_start)
        changes = {
            "neu": [wanted[k] for k in wanted if k not in sent],
            # Bring finds its item by name: an other amount goes under the name it got
            "menge": [(sent[k][0], wanted[k][1]) for k in wanted if k in sent and sent[k][1] != wanted[k][1]],
            "weg": [sent[k][0] for k in sent if k not in wanted] + doubles,
        }
        after = {(sent[k][0] if k in sent else n): m for k, (n, m) in wanted.items()}
        return changes, after

    def bring_status(self, week_start: date) -> dict:
        """For the shopping page: handed over yet, when, and what changed since (names)."""
        changes, _ = self._bring_plan(week_start)
        stamp = self.store.meta(f"bring_stand:{week_start.isoformat()}") or ""
        return {
            "an": bool(self.webhook_url),
            "uebergeben": bool(stamp) or bool(self.store.bring_sent(week_start)),
            "stand": f"{datetime.fromisoformat(stamp):%d.%m., %H:%M}" if stamp else "",
            "neu": [n for n, _ in changes["neu"]],
            "menge": [n for n, _ in changes["menge"]],
            "weg": changes["weg"],
        }

    def send_to_bring(self, week_start: date, person: str = "") -> dict:
        """ "An Bring übergeben" / "Bring aktualisieren": send the difference, awaited so a failure is
        reported; the new state is remembered only once Home Assistant has it. Returns the counts."""
        if not self.webhook_url:
            raise LookupError("Home Assistant ist nicht verbunden (HA_WEBHOOK_URL fehlt).")
        changes, after = self._bring_plan(week_start)
        counts = {k: len(v) for k, v in changes.items()}
        if any(counts.values()):
            payload = {
                "titel": "Einkaufsliste",
                "art": "bring_sync",
                "liste": self.bring_list(),
                "offen": [{"name": n, "menge": m} for n, m in changes["neu"] + changes["menge"]],
                "weg": changes["weg"],
                "von": person,
            }
            if not self._post_webhook(payload):
                raise LookupError("Home Assistant ist nicht erreichbar, Bring wurde nicht aktualisiert.")
        self.store.set_bring_sent(week_start, after)
        self.store.set_meta(f"bring_stand:{week_start.isoformat()}", datetime.now().isoformat(timespec="seconds"))
        return counts

    def set_item_done(self, item_id: int, done: bool, person: str = "") -> bool:
        week_start = self.store.shopping_week(item_id)
        if week_start is None or not self.store.set_shopping_done(item_id, done, person):
            return False
        return True

    def _remember_removed(self, week_start: date, items: list[dict]) -> None:
        """Collected ingredients deleted here stay off the week's list (see _removed_by_hand)."""
        removed = {shopping.item_key(i["name"]): i["recipes"] for i in items if not i["manual"]}
        if removed:
            self.store.remember_removed_shopping(week_start, removed)

    def delete_item(self, item_id: int) -> list[dict]:
        """Delete one entry; returns it as it was, for Rückgängig (restore_items)."""
        week_start = self.store.shopping_week(item_id)
        if week_start is None:
            return []
        item = next((i for i in self.store.shopping(week_start) if i["id"] == item_id), None)
        if item is None:
            return []
        self._remember_removed(week_start, [item])
        self.store.delete_shopping_item(item_id)
        return [item]

    def restore_items(self, week_start: date, items: list[dict]) -> int:
        """Rückgängig for deleting: the entries come back with their tick, and collecting again
        no longer leaves them out."""
        rows = []
        for i in items:  # sent back by the browser: take only what a deleted entry can be
            try:
                rows.append(
                    {
                        "id": int(i["id"]),
                        "name": str(i["name"]).strip()[:200],
                        "amount": str(i.get("amount") or "")[:100],
                        "group": str(i.get("group") or "Sonstiges")[:100],
                        "recipes": str(i.get("recipes") or "")[:500],
                        "manual": bool(i.get("manual")),
                        "position": int(i.get("position") or 0),
                        "done": bool(i.get("done")),
                        "done_by": str(i.get("done_by") or "")[:100],
                    }
                )
            except KeyError, TypeError, ValueError, AttributeError:
                raise ValueError("Ungültiger Eintrag zum Wiederherstellen.") from None
        rows = [r for r in rows if r["name"]]
        back = self.store.restore_shopping(week_start, rows)
        if back:
            self.store.forget_removed_shopping(week_start, [shopping.item_key(r["name"]) for r in back])
        return len(back)

    def set_all_done(self, week_start: date, done: bool, person: str = "") -> int:
        return self.store.set_all_shopping_done(week_start, done, person)

    def remove_done(self, week_start: date) -> list[dict]:
        """Delete every ticked entry; returns them as they were, for Rückgängig."""
        done = [i for i in self.store.shopping(week_start) if i["done"]]
        self._remember_removed(week_start, done)  # bought: collecting again must not bring it back open
        # exactly the ones read: one ticked on another phone meanwhile stays (and can be removed next time)
        self.store.delete_shopping_items([i["id"] for i in done])
        return done

    def add_shopping_item(self, week_start: date, name: str, amount: str = "", person: str = "") -> int:
        """Put something on the list by hand and tell Home Assistant (push to the phones). Without an
        amount of its own, one typed in front of the name ("500 g Hack") is split off."""
        if not amount:
            name, amount = shopping.split_entry(name)
        item_id = self.store.add_shopping_item(week_start, name, amount)
        if self.webhook_url:
            what = f"{name} ({amount})" if amount else name
            who = person or "Jemand"
            payload = {
                "titel": "Einkaufsliste",
                "nachricht": f"{who} hat {what} auf die Liste gesetzt.",
                "art": "einkauf",
                "von": person,
                "eintrag": name,
                "menge": amount,
            }
            self._post_async(payload)
        return item_id

    def _post_async(self, payload: dict, on_success=None) -> None:
        """Send a notification in the background: the page must not wait for Home Assistant.
        `on_success` runs only when Home Assistant took it."""

        def run() -> None:
            if self._post_webhook(payload) and on_success:
                on_success()

        threading.Thread(target=run, name="ha-webhook", daemon=True).start()

    def _post_webhook(self, payload: dict) -> bool:
        try:
            req = urllib.request.Request(
                self.webhook_url, json.dumps(payload).encode(), {"Content-Type": "application/json"}
            )
            urllib.request.urlopen(req, timeout=5).close()
            return True
        except OSError, ValueError:  # ValueError: HA_WEBHOOK_URL without http(s)://
            return False  # best effort; callers that must know check the result

    # Automatic sync -----------------------------------------------------------

    def auto_sync_tick(self) -> bool:
        """Ask Paprika's change counters and start a background sync if recipes or categories changed."""
        if self.paprika is None or self.sync_status()["laeuft"]:
            return False
        try:
            counters = self.paprika.change_counters()
        except PaprikaError as e:
            self.store.set_meta("auto_check", f"{datetime.now():%d.%m.%Y %H:%M} – {e}")
            self._fault("paprika", f"Der Abgleich mit Paprika klappt nicht: {e}")
            return False
        key = json.dumps({k: counters.get(k) for k in ("recipes", "categories")}, sort_keys=True)
        self.store.set_meta("auto_check", f"{datetime.now():%d.%m.%Y %H:%M}")
        if key == self.store.meta("paprika_counters") and self.store.meta("last_sync"):
            self._fault_over("paprika")
            return False
        self._counters_after_sync = key
        self.start_sync()
        return True

    def start_auto_sync(self) -> None:
        """Background loop: Paprika check every config.sync_minutes (0 = off), reminder once a day."""
        minutes = self.config.sync_minutes
        if self._auto_thread is not None:
            return

        def loop() -> None:
            if self._auto_stop.wait(20):  # let the server come up first
                return
            next_sync = 0.0
            while True:
                try:
                    if minutes > 0 and time.monotonic() >= next_sync:
                        next_sync = time.monotonic() + minutes * 60
                        self.auto_sync_tick()
                    for tick in (
                        self.reminder_tick,
                        self.morning_tick,
                        self.rating_tick,
                        self.draft_tick,
                        self.approve_tick,
                    ):
                        try:
                            tick()
                            if tick == self.draft_tick:
                                self._fault_over("entwurf")
                        except Exception as e:  # noqa: BLE001 - one failing message must not stop the others
                            logging.getLogger(__name__).exception("Meldung fehlgeschlagen")
                            if tick == self.draft_tick:
                                self._fault("entwurf", f"Der Entwurf für die nächste Woche ist ausgefallen: {e}")
                except Exception:  # noqa: BLE001 - never let the scheduler die
                    log.exception("Zeitplan: ein Durchlauf ist fehlgeschlagen")
                if self._auto_stop.wait(60):
                    return

        self._auto_thread = threading.Thread(target=loop, name="paprika-auto-sync", daemon=True)
        self._auto_thread.start()

    def stop_auto_sync(self) -> None:
        self._auto_stop.set()

    def try_sync_paprika(self) -> str | None:
        """Sync if configured; on failure keep the existing recipes and return the error."""
        if self.paprika is None:
            return None
        try:
            self.sync_paprika()
            return None
        except PaprikaError as e:
            self.store.set_meta("last_sync_error", f"{datetime.now():%d.%m.%Y %H:%M} – {e}")
            self._fault("paprika", f"Der Abgleich mit Paprika klappt nicht: {e}")
            return str(e)

    @staticmethod
    def resolve_week(which: str, today: date | None = None) -> date:
        """'aktuell', 'naechste' or an ISO date inside the wanted week."""
        today = today or date.today()
        if which == "aktuell":
            return week_start_of(today)
        if which == "naechste":
            return week_start_of(today) + timedelta(weeks=1)
        return week_start_of(date.fromisoformat(which))

    # Days without lunch ------------------------------------------------------

    def skip_map(self, week_start: date) -> dict[date, str]:
        """Days of a week without lunch: holidays (unless overridden) plus days marked free."""
        end = week_start + timedelta(days=6)
        days = {d: f"Feiertag: {n}" for d, n in holidays_between(week_start, end, self.config.holiday_state).items()}
        for d, reason in self.store.skipdays(week_start, end).items():
            if reason == OVERRIDE:
                days.pop(d, None)
            else:
                days[d] = reason
        return days

    def _set_day_free(self, day: date, reason: str) -> WeekPlan | None:
        self.store.set_skipday(day, reason.strip() or "Kein Mittagessen")
        return self._replan_day(day)

    def _set_day_cooking(self, day: date) -> WeekPlan | None:
        self._mark_cooking(day)
        return self._replan_day(day)

    def _mark_cooking(self, day: date) -> None:
        week_start = week_start_of(day)
        if day in holidays_between(week_start, week_start + timedelta(days=6), self.config.holiday_state):
            self.store.set_skipday(day, OVERRIDE)  # cook on a holiday after all
        else:
            self.store.remove_skipday(day)

    def _replan_day(self, day: date) -> WeekPlan | None:
        week_start = week_start_of(day)
        plan = self.store.plan(week_start)
        if plan is None:
            return None
        keep = {m.day: m for m in plan.meals if m.day != day}
        plan.meals = self._plan(week_start, keep=keep)
        self._save(plan)
        return plan

    def _save(self, plan: WeekPlan) -> None:
        """Every plan change ends here: leftovers follow their dish, and a collected list follows the dishes."""
        self._relink_leftovers(plan)
        with self._watch(plan.week_start):
            self.store.save_plan(plan)

    def _relink_leftovers(self, plan: WeekPlan) -> None:
        """A Reste-Tag eats the dish of the lunch before it. If that is no longer the same dish
        (swapped, made free, picked anew), the Reste-Tag is planned like any other day."""
        stale, prev = set(), None
        for m in sorted(plan.meals, key=lambda m: m.day):
            if m.skipped:
                continue
            if m.leftovers and (prev is None or prev.leftovers or prev.recipe_uid != m.recipe_uid):
                stale.add(m.day)
            prev = m
        if stale:
            keep = {m.day: m for m in plan.meals if m.day not in stale}
            plan.meals = self._plan(plan.week_start, keep=keep)

    def eaten(self, plan: WeekPlan) -> WeekPlan:
        """The plan as it was eaten: Nachträge replace or add meals."""
        end = plan.week_start + timedelta(days=6)
        cooked = self.store.cooked(plan.week_start, end)
        return replace(plan, meals=with_cooked(plan.meals, cooked, (plan.week_start, end))) if cooked else plan

    def eaten_plan(self, week_start: date) -> WeekPlan | None:
        plan = self.store.plan(week_start)
        return self.eaten(plan) if plan else None

    # Ratings -----------------------------------------------------------------

    def rate(self, recipe_uid: str, day: date, verdict: str, person: str = "") -> bool:
        """Rating after a meal, one per person: gut / mittel / schlecht, or "nie" (never plan again).
        Returns whether the dish just became Kinder-OK: a "gut" as its very first rating does that (and
        writes the category to Paprika), from a child once the family has children entered (see
        _speaks_for_kids). A Neu dish joins the rotation as before, without the announcement."""
        if verdict not in ("gut", "mittel", "schlecht", "nie"):
            raise ValueError("Bewertung: gut, mittel, schlecht oder nie")
        self._not_called_off(day)
        learned = False
        if verdict == "nie":
            self.store.set_feedback(recipe_uid, "nein")
            verdict = "schlecht"
        elif verdict == "gut":
            r = self.store.recipe(recipe_uid)
            if r and recipe_uid not in self.store.feedback():
                rated_before = any(
                    x["uid"] == recipe_uid
                    and (x["day"], x["person"]) != (day, person)
                    and self._speaks_for_kids(x["person"])
                    for x in self.store.ratings()
                )
                if r.has_tag(self.config.new_tag):
                    self.store.set_feedback(recipe_uid, "ok")  # a new dish that went down well joins the rotation
                elif not r.has_tag(self.config.kid_tag) and not rated_before and self._speaks_for_kids(person):
                    # only the very first rating teaches: a "gut" after "ging so", or after the family
                    # took Kinder-OK back, changes the weight and nothing else
                    learned = True
                    self.store.set_feedback(recipe_uid, "ok")  # counts at once, also if Paprika is away
                    self._write_kid_tag(recipe_uid, True)
        self.store.set_rating(recipe_uid, day, verdict, person)
        return learned

    def _speaks_for_kids(self, person: str) -> bool:
        """May this person's "gut" make a dish Kinder-OK? Children, and a rating without a name (the
        family's, e.g. from the notification). A known adult only while no child is entered."""
        family = self.family()
        if not person or not any(m["child"] for m in family):
            return True
        return any(m["child"] and m["shown"] == person for m in family)

    @staticmethod
    def verdict(votes: list[dict]) -> str | None:
        """Several ratings in one word: the average, and "mittel" when they are divided."""
        if not votes:
            return None
        mean = sum(VOTE[v["verdict"]] for v in votes) / len(votes)
        return "gut" if mean > 1 / 3 else ("schlecht" if mean < -1 / 3 else "mittel")

    def votes(self, start: date, end: date) -> dict[tuple[str, date], list[dict]]:
        """The ratings of the meals from start to end, by recipe and day."""
        out: dict[tuple[str, date], list[dict]] = {}
        for r in self.store.ratings():
            if start <= r["day"] <= end:
                out.setdefault((r["uid"], r["day"]), []).append(r)
        return out

    def dish_on(self, day: date) -> Meal:
        """The dish cooked on `day`, as eaten: what „Wie war's?“ is about."""
        plan = self.eaten_plan(week_start_of(day))
        meal = next((m for m in plan.meals if m.day == day), None) if plan else None
        if meal is None or not meal.recipe_uid or meal.skipped or meal.leftovers:
            raise KeyError(f"Am {day:%d.%m.} gibt es kein Gericht zum Bewerten.")
        return meal

    def rate_dish(self, recipe_uid: str, day: date, verdict: str, person: str = "") -> bool:
        """A rating from a page: only for the dish that was on the table that day. A page from before
        the plan changed (another phone) must not rate, or teach Kinder-OK to, a dish nobody ate."""
        was = self.store.cooked(day, day).get(day)
        plan = self.store.plan(week_start_of(day))
        meal = next((m for m in plan.meals if m.day == day and not m.skipped), None) if plan else None
        eaten = was.recipe_uid if was else (meal.recipe_uid if meal else None)
        if not recipe_uid or eaten != recipe_uid:
            raise ValueError("An dem Tag steht inzwischen etwas anderes im Plan. Bitte die Seite neu laden.")
        return self.rate(recipe_uid, day, verdict, person)

    def rate_day(self, day: date, verdict: str, person: str = "") -> str:
        """Rate what was eaten on `day` (the answer to „Wie war's?“). Returns the dish's name."""
        meal = self.dish_on(day)
        self.rate(meal.recipe_uid, day, verdict, person)
        return meal.name

    def _write_kid_tag(self, uid: str, on: bool) -> None:
        """Kinder-OK to Paprika in the background; best effort, the local Rückmeldung already counts."""
        if self.paprika is None:
            return

        previous = self._kid_thread

        def run() -> None:
            tag = [self.config.kid_tag]
            if previous is not None:
                previous.join()  # add, then take back: in the order the family did it
            try:
                self.edit_recipe_tags(uid, tag if on else [], [] if on else tag)
            except (PaprikaError, KeyError, RuntimeError, OSError) as e:
                logging.getLogger(__name__).warning("Kinder-OK für %s nicht nach Paprika geschrieben: %s", uid, e)

        self._kid_thread = threading.Thread(target=run, name="kinder-ok", daemon=True)
        self._kid_thread.start()

    def unlearn_kid_ok(self, recipe_uid: str) -> None:
        """Take back „jetzt Kinder-OK“ after a rating: the Rückmeldung goes, and the category in Paprika."""
        r = self.store.recipe(recipe_uid)
        if r is None or self.store.feedback().get(recipe_uid) != "ok" or r.has_tag(self.config.new_tag):
            raise ValueError("Das Rezept ist nicht über eine Bewertung Kinder-OK geworden.")
        self.store.remove_feedback(recipe_uid)
        self._write_kid_tag(recipe_uid, False)

    def rating_weights(self) -> dict[str, float]:
        """Chance multiplier per recipe from the family's ratings (1.0 = neutral, 0.4..1.6)."""
        meals: dict[tuple[str, date], list[int]] = {}
        for r in self.store.ratings():
            meals.setdefault((r["uid"], r["day"]), []).append(VOTE[r["verdict"]])
        scores: dict[str, list[float]] = {}
        for (uid, _), votes in meals.items():  # each meal counts once, however many people rated it
            scores.setdefault(uid, []).append(sum(votes) / len(votes))
        return {uid: max(0.4, min(1.6, 1 + 0.6 * sum(s) / len(s))) for uid, s in scores.items()}

    def planning_recipes(self) -> list[Recipe]:
        """Recipes as the planner sees them: a confirmed cooking time fills in where Paprika has none."""
        times = self.store.cooktimes()
        return [
            replace(r, total_time=f"{times[r.uid]} Min.") if r.uid in times and minutes(r.total_time) is None else r
            for r in self.store.recipes()
        ]

    def season_of(self, month: int) -> dict[str, tuple[list[str], list[str]]]:
        """Per recipe: (produce in season, clearly seasonal produce out of season) in `month`;
        only recipes that name any. Rebuilt when the raw recipe cache changes."""
        cached = getattr(self, "_season", None)
        if cached is None or cached[0] != self.store.cache_generation:
            cached = self._season = (self.store.cache_generation, {})
        if month in cached[1]:
            return cached[1][month]
        out = {}
        for uid, (_, raw) in self.store.paprika_cache().items():
            found = season.seasonal(shopping.ingredient_lines(raw.get("ingredients") or ""), month)
            if found[0] or found[1]:
                out[uid] = found
        cached[1][month] = out
        return out

    def plan_weights(self, week_start: date) -> dict[str, float]:
        """Chance factor per recipe: the family's ratings times the season of that week."""
        weights = dict(self.rating_weights())
        for uid, (_ins, outs) in self.season_of((week_start + timedelta(days=2)).month).items():
            weights[uid] = weights.get(uid, 1.0) * (season.OUT_OF_SEASON if outs else season.IN_SEASON)
        return weights

    def _plan(self, week_start: date, keep=None, exclude=(), anew: bool = False) -> list:
        """Plan the days not in `keep`. Days that were planned under an earlier weekly schedule keep
        their place and theme, so changing one never makes it vanish; only planning the whole week
        `anew` follows the schedule alone."""
        config = self.config
        old = None if anew else self.store.plan(week_start)
        known = {rule.weekday for rule in config.days}
        extra = [
            DayRule(m.day.weekday(), m.theme or ANY_THEME)
            for m in (old.meals if old else [])
            if m.day.weekday() not in known
        ]
        if extra:
            config = replace(config, days=tuple(sorted([*config.days, *extra], key=lambda d: d.weekday)))
        return plan_week(
            week_start,
            self.planning_recipes(),
            config,
            last_cooked=self.store.last_cooked(week_start),
            feedback=self.store.feedback(),
            rng=self.rng,
            keep=keep,
            exclude=exclude,
            skip=self.skip_map(week_start),
            weights=self.plan_weights(week_start),
            avoid=self.avoided_uids(),
            quick=self.store.quickdays(week_start, week_start + timedelta(days=6)),
            themes=self.store.themedays(week_start, week_start + timedelta(days=6)),
            forbidden=self.allergy_hits(),
            use_up=self.use_up_hits(),
            packs=self.open_packs(),
            use_up_since=self.use_up_since(),
        )

    # Dislikes, allergies, what must go -------------------------------------------

    def family_dislikes(self) -> list[str]:
        """What "the children" don't like, entered for all of them together ("Pilze, Oliven")."""
        return self.words(self.store.meta("abneigungen") or "")

    def dislikes(self) -> list[str]:
        """Everything someone does not like: the common list and each person's."""
        own = [w for m in self.store.family() for w in self.words(m["dislikes"])]
        return list(dict.fromkeys([*self.family_dislikes(), *own]))

    def save_dislikes(self, text: str) -> None:
        self.store.set_meta("abneigungen", self._word_list(text))

    def allergies(self) -> list[str]:
        return list(dict.fromkeys(w for m in self.store.family() for w in self.words(m["allergies"])))

    def allergy_hits(self) -> dict[str, frozenset[str]]:
        """Per recipe the allergies it names; Tischlein never plans these by itself."""
        return self._indexed("_allergic", self.allergies(), lambda words, _: allergens.containing(words, self._texts()))

    def _texts(self) -> dict[str, list[str]]:
        """Everything an allergy may be named in: the recipe's name and its full ingredient text."""
        raws = self.store.paprika_cache()
        return {
            r.uid: [r.name, *(raws[r.uid][1].get("ingredients") or "").splitlines()] if r.uid in raws else [r.name]
            for r in self.store.recipes()
        }

    def allergies_in(self, recipe_uid: str | None) -> str:
        """The allergies a planned dish names, for the warning beside it; "" when there are none."""
        return ", ".join(sorted(self.allergy_hits().get(recipe_uid or "", ())))

    def unreadable_uids(self) -> set[str]:
        """Recipes without ingredients in Paprika: nothing to check an allergy against."""
        return {r.uid for r in self.store.recipes() if not self.ingredient_index().get(r.uid)}

    def _indexed(self, name: str, words: list[str], find) -> dict[str, frozenset[str]]:
        """`find(words, ingredient index)`, kept until the raw cache or the words change."""
        if not words:
            return {}
        key = (self.store.cache_generation, tuple(words))
        cached = getattr(self, name, None)
        if cached is None or cached[0] != key:
            cached = (key, find(words, self.ingredient_index()))
            setattr(self, name, cached)
        return cached[1]

    def use_up(self, today: date | None = None) -> list[str]:
        """„Muss weg“: what lies in the fridge and should be cooked soon, oldest first."""
        since = ((today or date.today()) - timedelta(days=USE_UP_DAYS)).isoformat()
        entries = json.loads(self.store.meta("muss_weg") or "{}")
        return [w for w, day in entries.items() if day >= since]

    def use_up_since(self) -> dict[str, date]:
        """The day each „Muss weg“ was entered."""
        return {w: date.fromisoformat(d) for w, d in json.loads(self.store.meta("muss_weg") or "{}").items()}

    def add_use_up(self, text: str, today: date | None = None) -> None:
        today = today or date.today()
        entries = json.loads(self.store.meta("muss_weg") or "{}")
        kept = {w: entries[w] for w in self.use_up(today)}
        known = {w.casefold() for w in kept}
        words = [w[:40] for w in self.words(text)]
        if not words:
            raise ValueError("Was muss weg? Bitte eine Zutat eintragen.")
        kept.update({w: today.isoformat() for w in words if w.casefold() not in known})
        self.store.set_meta("muss_weg", json.dumps(kept, ensure_ascii=False))

    def remove_use_up(self, word: str) -> None:
        entries = json.loads(self.store.meta("muss_weg") or "{}")
        entries.pop(word, None)
        self.store.set_meta("muss_weg", json.dumps(entries, ensure_ascii=False))

    def use_up_hits(self) -> dict[str, frozenset[str]]:
        return self._indexed("_use_up", self.use_up(), ingredients.naming)

    def open_packs(self) -> dict[str, frozenset[str]]:
        """Per recipe the perishables of which it leaves a part of the pack, at the family's portions."""
        key = (self.store.cache_generation, self.config.portions)
        cached = getattr(self, "_open_packs", None)
        if cached is None or cached[0] != key:
            out = {}
            for uid, (_, raw) in self.store.paprika_cache().items():
                base = shopping.base_servings(raw.get("servings")) or self.config.portions
                found = ingredients.opened_packs(raw.get("ingredients") or "", self.config.portions / base)
                if found:
                    out[uid] = found
            cached = self._open_packs = (key, out)
        return cached[1]

    def use_notes(self, plan: WeekPlan) -> dict[date, str]:
        """Why a dish fits this week's fridge: it uses what must go, or shares an open pack."""
        must_go, packs = self.use_up_hits(), self.open_packs()
        cooked = [m for m in plan.meals if m.recipe_uid and not m.skipped and not m.leftovers]
        notes = {}
        for m in cooked:
            parts = []
            if words := must_go.get(m.recipe_uid):
                parts.append("Verbraucht " + ", ".join(sorted(words)))
            for other in cooked:
                shared = packs.get(m.recipe_uid, frozenset()) & packs.get(other.recipe_uid, frozenset())
                if other.day != m.day and shared:
                    parts.append(f"Teilt sich {', '.join(sorted(shared))} mit {self._wd(other.day)}")
            if parts:
                notes[m.day] = " · ".join(parts)
        return notes

    def ingredient_index(self) -> dict[str, list[str]]:
        """Ingredient names per recipe (no amounts, no headings), rebuilt when the raw cache changes."""
        key = self.store.cache_generation
        cached = getattr(self, "_ingredient_index", None)
        if cached and cached[0] == key:
            return cached[1]
        index = {}
        for uid, (_, raw) in self.store.paprika_cache().items():
            lines = shopping.ingredient_lines(raw.get("ingredients", ""))
            index[uid] = list(dict.fromkeys(shopping.parse_line(line)["name"] for line in lines))
        self._ingredient_index = (key, index)
        return index

    def avoided_uids(self) -> set[str]:
        """Recipes whose ingredients name a dislike (how words match: ingredients.naming)."""
        return set(self._indexed("_avoided", self.dislikes(), ingredients.naming))

    def _set_quick(self, day: date, on: bool) -> WeekPlan | None:
        """Mark a day as short on time. A draft keeps a dish that is already quick, otherwise picks a
        quick one; if the theme has none, the planned dish stays."""
        self.store.set_quickday(day, on)
        plan = self.store.plan(week_start_of(day))
        if plan is None or plan.status != "entwurf" or not on:
            return plan
        current = next((m for m in plan.meals if m.day == day), None)
        recipes = {r.uid: r for r in self.planning_recipes()}
        if (
            current is None
            or current.skipped
            or current.leftovers  # eats what the day before cooks, however little time there is
            or (current.recipe_uid in recipes and is_quick(recipes[current.recipe_uid]))
        ):
            return plan
        new = self._replan_day(day)
        picked = next((m for m in new.meals if m.day == day), None) if new else None
        if picked is None or picked.recipe_uid not in recipes or not is_quick(recipes[picked.recipe_uid]):
            self._save(plan)  # nothing quick for this theme: keep what was planned
            return plan
        return new

    def _generate(self, week_start: date, notify: bool = False, today: date | None = None) -> WeekPlan:
        """Plan the week anew. Dishes picked by hand stay, and so do their leftovers. An approved
        week is never re-rolled (Sous-Chef: only the family changes what is in the calendar)."""
        old = self.store.plan(week_start)
        if old and old.status == "freigegeben":
            raise ValueError("Die Woche ist freigegeben. Zum neu Planen erst „Wieder bearbeiten“.")
        rated = {(r["uid"], r["day"]) for r in self.store.ratings()}  # eaten, so it is not up for a new roll
        keep = {m.day: m for m in (old.meals if old else []) if m.chosen or (m.recipe_uid, m.day) in rated}
        for m in old.meals if old else []:
            if m.leftovers and any(k.recipe_uid == m.recipe_uid for k in keep.values()):
                keep[m.day] = m
        wished = self._wished(week_start, keep, today)
        keep.update(wished)
        plan = WeekPlan(week_start, "entwurf", self._plan(week_start, keep=keep, anew=True))
        self._save(plan)
        for m in wished.values():
            self.store.set_wish(m.recipe_uid, False)
        if notify:
            self._notify(plan)
        return plan

    # Wunschliste ---------------------------------------------------------------

    def _wish_day(self, r: Recipe, days: list[date]) -> date | None:
        """The first of `days` whose theme the recipe has, else the first one."""
        fits = (d for d in days if self.theme_of(d) == ANY_THEME or r.has_tag(self.theme_of(d)))
        return next(fits, days[0] if days else None)

    def _wished(self, week_start: date, keep: dict[date, Meal], today: date | None = None) -> dict[date, Meal]:
        """Wished recipes for a coming week, each on a free planning day (its theme day if there is
        one), oldest wish first. They count as picked by hand."""
        today = today or date.today()
        if week_start <= today:  # the wish list is for the weeks ahead
            return {}
        skip = self.skip_map(week_start)
        days = [week_start + timedelta(days=rule.weekday) for rule in self.config.days]
        days = [d for d in days if d not in keep and d not in skip]
        taken = {m.recipe_uid for m in keep.values()}
        feedback = self.store.feedback()
        out: dict[date, Meal] = {}
        for uid in self.store.wishes():
            r = self.store.recipe(uid)
            if r is None or feedback.get(uid) == "nein" or uid in taken:
                self.store.set_wish(uid, False)  # gone from Paprika, ruled out, or already in the week
                continue
            day = self._wish_day(r, days)
            if day is None:
                break  # the week is full; the rest waits for the next one
            is_new = r.has_tag(self.config.new_tag) and uid not in feedback
            out[day] = Meal(day, uid, r.name, self.theme_of(day), is_new=is_new, reason="Gewünscht", chosen=True)
            days.remove(day)
        return out

    def wishes(self) -> list[Recipe]:
        known = {r.uid: r for r in self.store.recipes()}
        return [known[u] for u in self.store.wishes() if u in known]

    def add_wish(self, recipe_uid: str, today: date | None = None) -> str:
        """„Nächste Woche einplanen“: into next week's draft right away if there is one, else onto the
        wish list for the next draft. Returns what happened, for the family to read."""
        today = today or date.today()
        r = self.store.recipe(recipe_uid)
        if r is None:
            raise KeyError(f"Rezept {recipe_uid} nicht gefunden")
        if self.store.feedback().get(recipe_uid) == "nein":
            raise ValueError(f"{r.name} ist als „nie wieder“ markiert und wird nicht geplant.")
        week_start = week_start_of(today) + timedelta(weeks=1)
        plan = self.store.plan(week_start)
        if plan is not None and any(m.recipe_uid == recipe_uid and not m.leftovers for m in plan.meals):
            day = next(m.day for m in plan.meals if m.recipe_uid == recipe_uid)
            return f"{r.name} steht schon am {WEEKDAY_NAMES[day.weekday()]} im Plan."
        if plan is not None and plan.status == "entwurf":
            open_days = [m.day for m in plan.meals if not (m.chosen or m.skipped or m.leftovers)]
            day = self._wish_day(r, sorted(open_days))
            if day is not None:
                with self._undoable(week_start) as note:
                    self._choose(day, recipe_uid, today)
                    note["label"] = f"{r.name} am {self._wd(day)} eingeplant"
                return f"{r.name} steht jetzt am {WEEKDAY_NAMES[day.weekday()]} im Entwurf für nächste Woche."
        self.store.set_wish(recipe_uid, True)
        if plan is not None and plan.status == "freigegeben":
            return f"Die nächste Woche ist schon freigegeben. {r.name} kommt in den Entwurf danach."
        return f"{r.name} kommt in den nächsten Wochenentwurf."

    def remove_wish(self, recipe_uid: str) -> None:
        self.store.set_wish(recipe_uid, False)

    # Vorschläge für Thema und Kochzeit ----------------------------------------------

    def _proposal_candidates(self) -> list[tuple[Recipe, bool, bool]]:
        """Lunch dishes that lack a theme or a cooking time and were not asked about yet:
        (recipe, needs theme, needs time)."""
        themes = json.dumps(sorted(self.config.themes), ensure_ascii=False)
        if self.store.meta("vorschlaege_themen") != themes:
            self.store.remove_proposals("thema", "")  # nothing fitted then; a new theme may fit now
            self.store.set_meta("vorschlaege_themen", themes)
        asked = {(p["uid"], p["kind"]) for p in self.store.proposals(None)}
        times = self.store.cooktimes()
        feedback = self.store.feedback()
        out = []
        for r in sorted(self.store.recipes(), key=lambda r: r.name.casefold()):
            if not is_lunch(r, self.config) or feedback.get(r.uid) == "nein":
                continue
            theme = not any(r.has_tag(t) for t in self.config.themes) and (r.uid, "thema") not in asked
            timed = minutes(r.total_time) is not None or r.uid in times or r.has_tag("Schnell")
            need_time = not timed and (r.uid, "zeit") not in asked
            if theme or need_time:
                out.append((r, theme, need_time))
        return out

    def proposal_backlog(self) -> int:
        return len(self._proposal_candidates())

    def generate_proposals(self, progress=None, only: set[str] | None = None) -> int:
        """Ask the LLM, a dozen recipes per request, and keep its proposals for the family to confirm.
        `only`: just these recipes (the new ones of a sync)."""
        client = self.llm()
        if client is None:
            raise LLMError("Kein LLM eingerichtet. In den Einstellungen Basis-URL, Schlüssel und Modell eintragen.")
        todo = [c for c in self._proposal_candidates() if only is None or c[0].uid in only]
        themes = list(self.config.themes)
        index = self.ingredient_index()
        batches = [todo[i : i + proposals.BATCH] for i in range(0, len(todo), proposals.BATCH)]
        found, error = 0, None
        if progress:
            progress(0, len(batches))
        for n, batch in enumerate(batches):
            listing = [
                {"nr": i + 1, "name": r.name, "zutaten": index.get(r.uid, [])} for i, (r, _, _) in enumerate(batch)
            ]
            try:
                answer = client.chat_json(proposals.SYSTEM, proposals.build_prompt(listing, themes), temperature=0.1)
                parsed = proposals.parse_answer(answer, themes, len(batch))
            except LLMError as e:
                error, parsed = e, {}
            for i, (r, need_theme, need_time) in enumerate(batch):
                got = parsed.get(i + 1)
                if got is None:
                    continue
                if need_theme:
                    self.store.add_proposals([(r.uid, "thema", got["thema"])])
                    if not got["thema"]:  # no theme fits: remember, so it is not asked again
                        self.store.set_proposal(r.uid, "thema", "abgelehnt")
                    found += bool(got["thema"])
                if need_time:
                    self.store.add_proposals([(r.uid, "zeit", str(got["minuten"] or ""))])
                    if not got["minuten"]:  # the model named no time: do not ask again
                        self.store.set_proposal(r.uid, "zeit", "abgelehnt")
                    found += bool(got["minuten"])
            if progress:
                progress(n + 1, len(batches))
        if not found and error is not None:
            raise error
        return found

    def proposals_status(self) -> dict:
        with self._state_lock:
            return dict(self._proposal_state)

    def _start_proposal_job(self, work, total: int) -> dict:
        with self._state_lock:
            if self._proposal_state["laeuft"]:
                return dict(self._proposal_state)
            self._proposal_state = {"laeuft": True, "fertig": 0, "gesamt": total, "ergebnis": None, "fehler": None}
            state = dict(self._proposal_state)

        def progress(done: int, of: int) -> None:
            with self._state_lock:
                self._proposal_state.update(fertig=done, gesamt=of)

        def run() -> None:
            result: dict = {}
            try:
                result["ergebnis"] = work(progress)
            except (LLMError, PaprikaError, KeyError) as e:
                result["fehler"] = str(e.args[0]) if isinstance(e, KeyError) else str(e)
            except Exception as e:  # noqa: BLE001 - show it instead of a silently dead thread
                result["fehler"] = f"Unerwarteter Fehler: {e}"
                raise
            finally:
                with self._state_lock:
                    self._proposal_state.update(laeuft=False, **result)

        self._proposal_thread = threading.Thread(target=run, name="vorschlaege", daemon=True)
        self._proposal_thread.start()
        return state

    def start_proposals(self) -> dict:
        if self.llm() is None:
            raise LLMError("Kein LLM eingerichtet. In den Einstellungen Basis-URL, Schlüssel und Modell eintragen.")
        total = -(-len(self._proposal_candidates()) // proposals.BATCH)
        return self._start_proposal_job(self.generate_proposals, total)

    def _remember_new_recipes(self, uids: set[str]) -> None:
        """Recipes a sync brought: the next propose_new asks the LLM about them (and only them)."""
        known = set(json.loads(self.store.meta("vorschlaege_neu") or "[]"))
        self.store.set_meta("vorschlaege_neu", json.dumps(sorted(known | uids)))

    def propose_new(self) -> int:
        """After a sync: proposals for the recipes it brought, each asked once (the backlog stays with
        "Vorschläge holen"), and a message to the family when new ones wait (Home Assistant)."""
        uids = set(json.loads(self.store.meta("vorschlaege_neu") or "[]"))
        if not uids:
            return 0
        self.store.set_meta("vorschlaege_neu", "[]")  # asked once, whatever the answer: no asking at every sync
        if self.llm() is None:
            return 0
        found = self.generate_proposals(only=uids)
        if found and self.webhook_url:
            n = self.proposal_count()
            what = "1 Vorschlag" if n == 1 else f"{n} Vorschläge"
            self._post_webhook(  # the sync thread: no need to wait in yet another one
                {
                    "titel": "Tischlein",
                    "nachricht": f"{what} für Thema oder Kochzeit unter Rezepte zu prüfen.",
                    "art": "vorschlaege",
                    "anzahl": n,
                }
            )
        return found

    def _propose_after_sync(self) -> None:
        """Runs in the sync thread once the sync is through; a failure here is no failed sync and
        no error at "Vorschläge holen"."""
        try:
            self.open_proposals()  # drops what got a theme in Paprika meanwhile: the count stays right
            self.propose_new()
        except Exception:  # noqa: BLE001 - best effort, the family can still ask by hand
            log.exception("Vorschläge nach dem Abgleich fehlgeschlagen")

    def proposal_count(self) -> int:
        """Open proposals, each theme and each time counted: what the navigation shows."""
        return self.store.open_proposal_count()

    def open_proposals(self) -> list[dict]:
        """Open proposals per recipe: {"uid", "name", "thema", "minuten"} (either may be missing)."""
        known = {r.uid: r for r in self.store.recipes()}
        rows: dict[str, dict] = {}
        for p in self.store.proposals("offen"):
            r = known.get(p["uid"])
            if r is None:
                continue
            if p["kind"] == "thema" and any(r.has_tag(t) for t in self.config.themes):
                self.store.set_proposal(r.uid, "thema", None)  # got a theme by hand meanwhile
                continue
            row = rows.setdefault(r.uid, {"uid": r.uid, "name": r.name, "thema": "", "minuten": None})
            if p["kind"] == "thema":
                row["thema"] = p["value"]
            elif p["value"].isdigit():
                row["minuten"] = int(p["value"])
        return sorted(rows.values(), key=lambda x: x["name"].casefold())

    def answer_proposal(self, recipe_uid: str, kind: str, accept: bool) -> None:
        """Confirm or decline one proposal. A theme goes to Paprika as a category; a cooking time
        stays in Tischlein (Paprika is not filled with guessed times)."""
        self.open_proposals()  # drops what was settled by hand meanwhile
        p = next((x for x in self.store.proposals("offen") if x["uid"] == recipe_uid and x["kind"] == kind), None)
        if p is None:
            raise KeyError("Diesen Vorschlag gibt es nicht mehr.")
        if not accept:
            self.store.set_proposal(recipe_uid, kind, "abgelehnt")
            return
        if kind == "thema":
            self.edit_recipe_tags(recipe_uid, [p["value"]], [])
        else:
            self.store.set_cooktime(recipe_uid, int(p["value"]))
        self.store.set_proposal(recipe_uid, kind, None)

    def start_accept_proposals(self) -> dict:
        """Confirm every open proposal; the themes go to Paprika one by one in the background."""
        self.open_proposals()  # drops what was settled by hand meanwhile
        todo = [(p["uid"], p["kind"]) for p in self.store.proposals("offen")]
        todo.sort(key=lambda x: x[1] == "thema")  # times first: they need no Paprika
        if any(kind == "thema" for _, kind in todo) and self.paprika is None:
            raise PaprikaError("Zum Übernehmen der Themen muss Paprika verbunden sein.")

        def work(progress) -> int:
            for n, (uid, kind) in enumerate(todo):
                try:
                    self.answer_proposal(uid, kind, True)
                except KeyError:
                    pass  # answered meanwhile, or the recipe is gone
                progress(n + 1, len(todo))
            return len(todo)

        return self._start_proposal_job(work, len(todo))

    # Stöbern -----------------------------------------------------------------------

    def search_web(self, query: str, source: str = "chefkoch", kind: str = "gericht") -> list[dict]:
        """Browse Chefkoch (at least 4 stars, no paid recipes), Eat Smarter (lunch dishes), Cookidoo
        (at least 4 stars) or Food with Love (main dishes); with kind
        "kuchen" their cakes instead. Results are not kept; what the family
        takes goes the way of every Web-Rezept. Raises ValueError when the search does not answer."""
        query = " ".join(query.split())[:80]
        if not query:
            return []
        site = webrecipe.SOURCES.get(source)
        if site is None:
            raise ValueError("Diese Quelle kennt Tischlein nicht.")
        try:
            if source == "cookidoo":
                results = self._search_cookidoo(query, kind)
            elif source == "eatsmarter":
                body, _ = self.web_get(webrecipe.search_url(query, source, kind), 2_000_000, ("text/html",))
                results = webrecipe.eatsmarter_results(body.decode("utf-8", "replace"))
            elif source == "foodwithlove":
                body, _ = self.web_get(webrecipe.search_url(query, source, kind), 5_000_000, ("application/json",))
                results = webrecipe.foodwithlove_results(json.loads(body), query)
            else:
                body, _ = self.web_get(webrecipe.search_url(query, source, kind), 2_000_000, ("application/json",))
                results = webrecipe.search_results(json.loads(body))
        except (ValueError, TypeError) as e:
            raise ValueError(f"Die Suche bei {site} antwortet gerade nicht. Ein Rezept-Link geht weiterhin.") from e
        have = {webrecipe.normalize_url(r.source_url): r.uid for r in self.store.recipes() if r.source_url}
        for r in results:
            r["uid"] = have.get(webrecipe.normalize_url(r["url"]), "")
        return results

    def _search_cookidoo(self, query: str, kind: str = "gericht") -> list[dict]:
        """Cookidoo's search works in two steps: its search page hands out a key for the index, the
        index answers. The key is kept until shortly before it runs out; if the index refuses it
        earlier, it is fetched once more."""
        for attempt in (1, 2):
            key = self._cookidoo_key
            if key is None or key["until"] < time.time() + 300:
                page, _ = self.web_get(webrecipe.COOKIDOO_SEARCH, 2_000_000, ("text/html",))
                key = webrecipe.cookidoo_key(page.decode("utf-8", "replace"))
                if key is None:
                    raise ValueError("Cookidoo gibt keinen Suchschlüssel mehr heraus.")
                self._cookidoo_key = key
            try:
                body, _ = self.web_get(
                    webrecipe.cookidoo_search_url(key, query, kind), 2_000_000, ("application/json",)
                )
            except ValueError:
                self._cookidoo_key = None
                if attempt == 2:
                    raise
                continue
            return webrecipe.cookidoo_results(json.loads(body))
        return []

    def _swap(self, week_start: date, day: date) -> WeekPlan:
        plan = self._require(week_start)
        if plan.status == "freigegeben":
            raise ValueError("Die Woche ist freigegeben. Für ein anderes Gericht erst „Wieder bearbeiten“.")
        current = next((m for m in plan.meals if m.day == day), None)
        if current is None:
            raise KeyError(f"Kein Tag {day} im Plan")
        if current.leftovers:
            raise ValueError("Ein Reste-Tag isst, was davor gekocht wird. Erst „Reste morgen“ zurücknehmen.")
        # every dish shown on this day is out until the round is through: no going back and forth.
        # The round belongs to the dish it left on the day: planned anew, picked, moved or undone, it starts over.
        rounds = self._swap_rounds(week_start)
        entry = rounds.get(day.isoformat(), {})
        if entry.get("last") != current.recipe_uid:
            entry = {}
        shown = set(entry.get("shown", [])) | ({current.recipe_uid} if current.recipe_uid else set())
        keep = {m.day: m for m in plan.meals if m.day != day}
        plan.meals = self._plan(week_start, keep=keep, exclude=shown)
        picked = self._meal_on(plan, day)
        if current.recipe_uid and picked.recipe_uid is None:
            if len(shown) > 1:  # through: the dish stays as it was, the day card points on; next click starts over
                plan.meals = [current if m.day == day else m for m in plan.meals]
                rounds[day.isoformat()] = {"last": current.recipe_uid, "shown": [], "done": True}
            else:
                plan.meals = [
                    replace(current, reason="Keine Alternative zum Thema vorhanden") if m.day == day else m
                    for m in plan.meals
                ]
                rounds.pop(day.isoformat(), None)
        else:
            rounds[day.isoformat()] = {"last": picked.recipe_uid, "shown": sorted(shown), "done": False}
        self.store.set_meta(f"anderes-gericht:{week_start.isoformat()}", json.dumps(rounds))
        self._save(plan)
        return plan

    def _swap_rounds(self, week_start: date) -> dict:
        return json.loads(self.store.meta(f"anderes-gericht:{week_start.isoformat()}") or "{}")

    def swap_round_done(self, day: date) -> bool:
        """Anderes Gericht has shown every dish of the theme and the day still has the last one."""
        entry = self._swap_rounds(week_start_of(day)).get(day.isoformat(), {})
        if not entry.get("done"):
            return False
        plan = self.store.plan(week_start_of(day))
        meal = next((m for m in plan.meals if m.day == day), None) if plan else None
        return bool(meal and meal.recipe_uid == entry.get("last"))

    # Rückgängig ------------------------------------------------------------------------

    @staticmethod
    def _fingerprint(state: dict) -> str:
        return hashlib.sha256(json.dumps(state, sort_keys=True, default=str).encode()).hexdigest()

    def _mark(self, week_start: date, state: dict) -> str:
        """The week as a change left it, ratings included: Rückgängig puts dishes back, and a rating
        given since belongs to the dish that is there now."""
        end = week_start + timedelta(days=6)
        rated = sorted(
            (r["day"].isoformat(), r["uid"], r["person"], r["verdict"])
            for r in self.store.ratings()
            if week_start <= r["day"] <= end
        )
        return self._fingerprint({"state": state, "ratings": rated})

    @contextmanager
    def _undoable(self, week_start: date):
        """Remember the week as it was before a change, with the message the change sets in the
        yielded dict ("label"). One step per week. A failed change, or one that changed nothing,
        leaves the last step alone. The step also remembers the week as it was right after, so
        Rückgängig never throws away anything done later (portions, someone else's change)."""
        before = self.store.week_state(week_start)
        wishes = self.store.wishes()
        note = {"label": ""}
        yield note
        after = self.store.week_state(week_start)
        if note["label"] and after != before:
            record = {
                "label": note["label"],
                # wishes this change used up: Rückgängig puts them back on the list
                "wishes": [u for u in wishes if u not in self.store.wishes()],
                "at": datetime.now().isoformat(timespec="seconds"),
                "state": before,
                "after": self._mark(week_start, after),
            }
            self.store.set_meta(f"rueckgaengig:{week_start.isoformat()}", json.dumps(record))

    def _undo_record(self, week_start: date) -> dict | None:
        """The last step, only while the week is still exactly as that change left it."""
        raw = self.store.meta(f"rueckgaengig:{week_start.isoformat()}")
        if not raw:
            return None
        record = json.loads(raw)
        if record.get("after") != self._mark(week_start, self.store.week_state(week_start)):
            return None
        return record

    def last_change(self, week_start: date) -> dict | None:
        """The change "Rückgängig" would take back: {"label", "at"}, or None."""
        record = self._undo_record(week_start)
        return {"label": record["label"], "at": record["at"]} if record else None

    def undo(self, week_start: date) -> str:
        """Put the week back as it was before its last change. Returns what was taken back."""
        record = self._undo_record(week_start)
        if record is None:
            had_one = bool(self.store.meta(f"rueckgaengig:{week_start.isoformat()}"))
            raise ValueError(
                "Die Woche hat sich inzwischen geändert, das lässt sich nicht mehr zurücknehmen."
                if had_one
                else "Es gibt nichts zum Rückgängigmachen."
            )
        with self._watch(week_start):
            self.store.restore_week_state(week_start, record["state"])
        for uid in record.get("wishes", []):
            self.store.set_wish(uid, True)
        self.store.set_meta(f"rueckgaengig:{week_start.isoformat()}", "")
        return record["label"]

    @staticmethod
    def _wd(day: date) -> str:
        return WEEKDAY_NAMES[day.weekday()]

    @staticmethod
    def _dish(plan: WeekPlan | None, day: date) -> str:
        meal = next((m for m in plan.meals if m.day == day), None) if plan else None
        return meal.name if meal and meal.recipe_uid and not meal.skipped else ""

    def _not_called_off(self, *days: date) -> None:
        """A „Gab's nicht“ day keeps its planned dish until „Doch gekocht“: the pages offer nothing else
        there, and a page from before (another phone) must not plan it anew either."""
        for day in days:
            was = self.store.cooked(day, day).get(day)
            if was and was.nothing:
                raise ValueError(f"Am {self._wd(day)} gab es das Gericht nicht. „Doch gekocht“ nimmt das zurück.")

    def move(self, day: date, to: date, today: date | None = None) -> WeekPlan:
        self._not_called_off(day, to)
        with self._undoable(week_start_of(day)) as note:
            name = self._dish(self.store.plan(week_start_of(day)), day) or "Der freie Tag"
            plan = self._move(day, to, today)
            note["label"] = f"{name} auf {self._wd(to)} verschoben"
        return plan

    def swap(self, week_start: date, day: date) -> WeekPlan:
        self._not_called_off(day)
        with self._undoable(week_start) as note:
            plan = self._swap(week_start, day)
            note["label"] = f"{self._wd(day)}: jetzt {self._dish(plan, day) or 'nichts Passendes'}"
        return plan

    def choose(self, day: date, recipe_uid: str, today: date | None = None) -> WeekPlan:
        self._not_called_off(day)
        with self._undoable(week_start_of(day)) as note:
            plan = self._choose(day, recipe_uid, today)
            note["label"] = f"{self._dish(plan, day)} am {self._wd(day)}"
        return plan

    def set_theme(self, day: date, theme: str | None, today: date | None = None) -> WeekPlan | None:
        self._not_called_off(day)
        with self._undoable(week_start_of(day)) as note:
            plan = self._set_theme(day, theme, today)
            note["label"] = f"{self._wd(day)}: Thema {self.theme_of(day)}"
        return plan

    def set_leftovers(self, day: date, on: bool) -> WeekPlan:
        self._not_called_off(day)
        with self._undoable(week_start_of(day)) as note:
            plan = self._set_leftovers(day, on)
            nxt = self.next_lunch(plan, day)
            note["label"] = f"Reste am {self._wd(nxt.day)}" if on and nxt else "Kein Reste-Tag mehr"
        return plan

    def set_day_free(self, day: date, reason: str) -> WeekPlan | None:
        self._not_called_off(day)
        with self._undoable(week_start_of(day)) as note:
            plan = self._set_day_free(day, reason)
            note["label"] = f"{self._wd(day)}: kein Mittagessen"
        return plan

    def set_day_cooking(self, day: date) -> WeekPlan | None:
        self._not_called_off(day)
        plan = self.store.plan(week_start_of(day))
        if plan and any(m.day == day and not m.skipped for m in plan.meals):
            # a page from before: planning the day anew would roll a dish that is already there
            raise ValueError(f"Am {self._wd(day)} wird schon gekocht.")
        with self._undoable(week_start_of(day)) as note:
            plan = self._set_day_cooking(day)
            note["label"] = f"{self._wd(day)}: doch kochen"
        return plan

    def set_quick(self, day: date, on: bool) -> WeekPlan | None:
        self._not_called_off(day)
        with self._undoable(week_start_of(day)) as note:
            plan = self._set_quick(day, on)
            note["label"] = f"{self._wd(day)}: wenig Zeit" if on else f"{self._wd(day)}: wieder normal"
        return plan

    def generate(self, week_start: date, notify: bool = False, today: date | None = None) -> WeekPlan:
        with self._undoable(week_start) as note:
            plan = self._generate(week_start, notify, today)
            note["label"] = "Woche neu geplant"
        return plan

    def set_status(self, week_start: date, status: str, person: str = "", notify: bool = True) -> WeekPlan:
        with self._undoable(week_start) as note:
            plan = self._set_status(week_start, status, person, notify)
            note["label"] = "Woche freigegeben" if status == "freigegeben" else "Woche wieder in Bearbeitung"
        return plan

    def log_cooked(
        self, day: date, recipe_uid: str | None = None, name: str = "", person: str = "", today: date | None = None
    ) -> None:
        with self._undoable(week_start_of(day)) as note:
            again = self._log_cooked(day, recipe_uid, name, person, today)
            note["label"] = f"Nachgetragen für {self._wd(day)}"
            if again:
                note["label"] += f", {self._wd(again.day)} jetzt {again.name}"

    def set_not_cooked(self, day: date, person: str = "", today: date | None = None) -> str:
        """„Gab's nicht“: the planned dish of `day` was not cooked, and nothing took its place. It no
        longer counts (cooldown, Rückblick). Returns the dish's name; remove_cooked takes it back."""
        today = today or date.today()
        if day > today:
            raise ValueError("„Gab’s nicht“ geht für heute und vergangene Tage.")
        plan = self.store.plan(week_start_of(day))
        meal = next((m for m in plan.meals if m.day == day), None) if plan else None
        was = self.store.cooked(day, day).get(day)
        if meal is None or not meal.recipe_uid or meal.skipped or meal.leftovers or (was and was.nothing):
            raise KeyError(f"Am {day:%d.%m.} gibt es kein geplantes Gericht, das ausfallen könnte.")
        if was:  # something else was cooked: that is the Nachtrag's story, and it stays
            raise ValueError(f"Für {self._wd(day)} ist {was.name} nachgetragen. Erst den Nachtrag entfernen.")
        if any(r["uid"] == meal.recipe_uid and r["day"] == day for r in self.store.ratings()):
            raise ValueError(f"{meal.name} ist für diesen Tag schon bewertet, also gab es das.")
        with self._undoable(week_start_of(day)) as note:
            again = self._record_cooked(day, None, "", person, today)
            # the dish its Reste-Tag got instead, so that „Doch gekocht“ can bring the leftovers back
            self.store.set_meta(f"{NO_LEFTOVERS}:{day.isoformat()}", (again.recipe_uid or "") if again else "")
            note["label"] = f"{self._wd(day)}: {meal.name} gab es nicht"
            if again:
                note["label"] += f", {self._wd(again.day)} jetzt {again.name}"
        return meal.name

    def remove_cooked(self, day: date) -> None:
        with self._undoable(week_start_of(day)) as note:
            was = self.store.cooked(day, day).get(day)
            self._remove_cooked(day)
            note["label"] = f"{self._wd(day)}: doch gekocht" if was and was.nothing else "Nachtrag entfernt"
            rest = self._restore_leftovers(day) if was and was.nothing else None
            if rest:
                note["label"] += f", Reste wieder am {self._wd(rest.day)}"

    def _restore_leftovers(self, day: date) -> Meal | None:
        """„Doch gekocht“: the Reste-Tag that „Gab's nicht“ planned anew eats the leftovers again, as
        long as it still has the dish it got then and nobody ate or rated that."""
        uid = self.store.meta(f"{NO_LEFTOVERS}:{day.isoformat()}")
        plan = self.store.plan(week_start_of(day))
        own = next((m for m in plan.meals if m.day == day), None) if plan and uid else None
        if own is None or not own.recipe_uid or own.skipped or own.leftovers:
            return None
        rest = self.next_lunch(plan, day)
        if rest is None or rest.recipe_uid != uid or rest.leftovers or rest.chosen:
            return None
        if self.store.cooked(rest.day, rest.day):
            return None
        if any(r["uid"] == uid and r["day"] == rest.day for r in self.store.ratings()):
            return None
        return self.next_lunch(self._set_leftovers(day, True), day)

    # Moving, picking, themes, leftovers -------------------------------------------

    def theme_of(self, day: date) -> str:
        """The day's theme: a Themenwechsel for this week, else the weekly schedule."""
        override = self.store.themedays(day, day).get(day)
        rule = next((r for r in self.config.days if r.weekday == day.weekday()), None)
        return override or (rule.theme if rule else "")

    def theme_choices(self) -> list[str]:
        return [*self.config.themes, ANY_THEME]

    @staticmethod
    def _meal_on(plan: WeekPlan, day: date) -> Meal:
        meal = next((m for m in plan.meals if m.day == day), None)
        if meal is None:
            raise KeyError(f"Am {day:%d.%m.} ist kein Tag im Plan.")
        return meal

    @staticmethod
    def next_lunch(plan: WeekPlan, day: date) -> Meal | None:
        """The next day of the week with lunch after `day` (where its leftovers would go)."""
        return next((m for m in sorted(plan.meals, key=lambda m: m.day) if m.day > day and not m.skipped), None)

    def _move(self, day: date, to: date, today: date | None = None) -> WeekPlan:
        """Verschieben: the two days swap their dishes (a free day swaps too). The theme stays with the
        weekday; leftovers move with their dish to the lunch after its new day."""
        today = today or date.today()
        week_start = week_start_of(day)
        if week_start_of(to) != week_start or day == to:
            raise ValueError("Verschieben geht nur auf einen anderen Tag derselben Woche.")
        if min(day, to) < today:
            raise ValueError("Vergangene Tage lassen sich nicht verschieben.")
        plan = self._require(week_start)
        a, b = self._meal_on(plan, day), self._meal_on(plan, to)
        if a.leftovers or b.leftovers:
            raise ValueError("Ein Reste-Tag zieht mit seinem Gericht mit und lässt sich nicht selbst verschieben.")
        if a.skipped and b.skipped:
            return plan
        if a.skipped != b.skipped:  # the free day moves too
            free, cook = (day, to) if a.skipped else (to, day)
            reason = (a if a.skipped else b).reason
            self._mark_cooking(free)
            self.store.set_skipday(cook, reason)
        servings = self.store.servings(week_start, week_start + timedelta(days=6))

        def moved(m: Meal, dest: date, src: date) -> Meal:
            if m.skipped:
                return replace(m, day=dest, theme=self.theme_of(dest))
            why = f"Verschoben von {WEEKDAY_NAMES[src.weekday()]}"
            return replace(m, day=dest, theme=self.theme_of(dest), reason=why)

        owners = {m.recipe_uid for m in plan.meals if m.leftovers}
        movers = [m for m in (a, b) if m.recipe_uid in owners and not m.skipped]
        meals = {m.day: m for m in plan.meals if m.day not in (day, to)}
        for m in plan.meals:  # their old Reste-Tag is planned anew
            if m.leftovers and any(x.recipe_uid == m.recipe_uid for x in movers):
                meals.pop(m.day, None)
        meals[day], meals[to] = moved(b, day, to), moved(a, to, day)
        lunch_days = sorted(m.day for m in plan.meals if not meals.get(m.day, m).skipped)
        for m in movers:
            dish = meals[to if m is a else day]
            nxt = next((d for d in lunch_days if d > dish.day), None)
            if nxt is not None and not (nxt in meals and meals[nxt].leftovers):
                meals[nxt] = self._leftovers(dish, nxt)
        plan.meals = self._plan(week_start, keep=meals)
        self._save(plan)
        for src, dest, m in ((day, to, a), (to, day, b)):  # chosen portions go with the dish
            if m.recipe_uid and (src, m.recipe_uid) in servings:
                self.store.set_servings(dest, m.recipe_uid, servings[(src, m.recipe_uid)])
        return plan

    def _leftovers(self, dish: Meal, on: date) -> Meal:
        return Meal(
            on,
            dish.recipe_uid,
            f"Reste: {dish.name}",
            self.theme_of(on),
            reason=f"Reste von {WEEKDAY_NAMES[dish.day.weekday()]}",
            leftovers=True,
        )

    def _set_leftovers(self, day: date, on: bool) -> WeekPlan:
        """Reste-Tag: the next lunch day of the week eats what `day` cooks (no cooking, no shopping)."""
        plan = self._require(week_start_of(day))
        meal = self._meal_on(plan, day)
        if meal.skipped or meal.leftovers or not meal.recipe_uid:
            raise ValueError("Reste gibt es nur von einem geplanten Gericht.")
        nxt = self.next_lunch(plan, day)
        if on:
            if nxt is None:
                raise ValueError("Reste gibt es nur innerhalb der Woche.")
            plan.meals = [self._leftovers(meal, nxt.day) if m.day == nxt.day else m for m in plan.meals]
            self._save(plan)
            return plan
        if nxt is not None and nxt.leftovers:
            return self._replan_day(nxt.day) or plan
        return plan

    def has_leftovers(self, plan: WeekPlan, day: date) -> bool:
        nxt = self.next_lunch(plan, day)
        return bool(nxt and nxt.leftovers)

    def _set_theme(self, day: date, theme: str | None, today: date | None = None) -> WeekPlan | None:
        """Themenwechsel for one day of one week; None or the weekly theme goes back to the schedule.
        The day is planned anew right away (a free day or a Reste-Tag keeps what it has)."""
        today = today or date.today()
        if day < today:
            raise ValueError("Für vergangene Tage lässt sich das Thema nicht mehr ändern.")
        rule = next((r for r in self.config.days if r.weekday == day.weekday()), None)
        if rule is None:
            raise KeyError(f"Am {day:%d.%m.} wird nicht geplant.")
        if theme is not None and theme not in self.theme_choices():
            raise ValueError(f"Unbekanntes Thema: {theme}")
        self.store.set_themeday(day, None if theme in (None, rule.theme) else theme)
        plan = self.store.plan(week_start_of(day))
        meal = next((m for m in plan.meals if m.day == day), None) if plan else None
        if meal is None or meal.skipped or meal.leftovers:
            return plan
        return self._replan_day(day)

    def choice_hints(self, r: Recipe, day: date) -> list[str]:
        """Why the planner would not pick this dish on `day`; shown, never enforced (Rezept wählen)."""
        hints = [f"Allergie: {', '.join(sorted(a))}"] if (a := self.allergy_hits().get(r.uid)) else []
        last = self.store.last_cooked(day).get(r.uid)
        if last and last > day - timedelta(weeks=self.config.cooldown_weeks):
            hints.append(f"zuletzt am {last:%d.%m.}")
        new = r.has_tag(self.config.new_tag) and r.uid not in self.store.feedback()
        if not new and not (r.has_tag(self.config.kid_tag) or self.store.feedback().get(r.uid) == "ok"):
            hints.append(f"nicht {self.config.kid_tag}")
        if r.uid in self.avoided_uids():
            hints.append("enthält eine Abneigung")
        return hints

    def recipe_choices(self, day: date, query: str = "", hints: bool = True) -> list[dict]:
        """Recipes for Rezept wählen / Nachtrag: the day's theme first, flagged ones last."""
        theme = self.theme_of(day)
        feedback = self.store.feedback()
        q = query.strip().casefold()
        cfg = self.config

        def themed(r: Recipe) -> bool:
            if theme == ANY_THEME:
                return is_lunch(r, cfg)
            return bool(theme) and r.has_tag(theme)

        plan = self.store.plan(week_start_of(day)) if hints else None
        elsewhere = {
            m.recipe_uid: WEEKDAY_NAMES[m.day.weekday()]
            for m in (plan.meals if plan else [])
            if m.recipe_uid and m.day != day and not m.leftovers
        }
        out = []
        for r in self.store.recipes():
            if feedback.get(r.uid) == "nein" or (q and q not in r.name.casefold()):
                continue
            lunch = is_lunch(r, cfg)
            flags = self.choice_hints(r, day) if hints else []
            if r.uid in elsewhere:  # picking it here plans that day anew
                flags.insert(0, f"schon am {elsewhere[r.uid]}")
            out.append(
                {
                    "uid": r.uid,
                    "name": r.name,
                    "themed": themed(r),
                    "lunch": lunch,
                    "new": r.has_tag(cfg.new_tag) and r.uid not in feedback,
                    "hints": flags,
                }
            )
        out.sort(key=lambda x: (bool(x["hints"]), not x["themed"], not x["lunch"], x["name"].casefold()))
        return out

    def _choose(self, day: date, recipe_uid: str, today: date | None = None) -> WeekPlan:
        """Rezept wählen: put this dish on `day`. It stays when the week is re-rolled; rules only show
        as hints. A new dish picked by hand fills the week's new slot."""
        today = today or date.today()
        if day < today:
            raise ValueError("Was an einem vergangenen Tag gekocht wurde, kommt als Nachtrag dazu.")
        week_start = week_start_of(day)
        plan = self._require(week_start)
        current = self._meal_on(plan, day)
        if current.skipped:
            raise ValueError("An einem freien Tag erst „Doch kochen“ wählen.")
        r = self.store.recipe(recipe_uid)
        if r is None:
            raise KeyError(f"Rezept {recipe_uid} nicht gefunden")
        is_new = r.has_tag(self.config.new_tag) and r.uid not in self.store.feedback()
        # an allergy is worked out from the recipe wherever the meal shows (allergies_in), not kept as text
        hints = [h for h in self.choice_hints(r, day) if not h.startswith("Allergie: ")]
        meal = Meal(
            day,
            r.uid,
            r.name,
            self.theme_of(day),
            is_new=is_new,
            reason="; ".join(["Von Hand gewählt", *hints]),
            chosen=True,
        )
        # what was eaten stays as it was, also the same dish or the Neu dish earlier in the week
        rated = {(x["uid"], x["day"]) for x in self.store.ratings()}
        keep = {
            m.day: m
            for m in plan.meals
            if m.day != day
            and (
                m.day < today
                or (m.recipe_uid, m.day) in rated
                or (m.recipe_uid != r.uid and not (is_new and m.is_new and not m.chosen))
            )
        }
        for m in plan.meals:  # and the leftovers of a dish that stays are eaten as planned
            cooks = any(k.recipe_uid == m.recipe_uid and not k.leftovers and k.day < m.day for k in keep.values())
            if m.leftovers and m.day != day and cooks:
                keep[m.day] = m
        keep[day] = meal
        plan.meals = self._plan(week_start, keep=keep)
        self._save(plan)
        return plan

    # Nachträge -------------------------------------------------------------------

    def _log_cooked(
        self, day: date, recipe_uid: str | None = None, name: str = "", person: str = "", today: date | None = None
    ) -> Meal | None:
        """Nachtrag: what was cooked on `day`, planned or not. A recipe from Paprika counts like any
        cooked meal (cooldown, rating); free text only shows in the review."""
        today = today or date.today()
        if day > today:
            raise ValueError("Nachtragen geht für heute und vergangene Tage.")
        if recipe_uid:
            r = self.store.recipe(recipe_uid)
            if r is None:
                raise KeyError(f"Rezept {recipe_uid} nicht gefunden")
            name = r.name
        name = name.strip()
        if not name:
            raise ValueError("Was gab es? Ein Rezept wählen oder einen Namen eintragen.")
        return self._record_cooked(day, recipe_uid or None, name[:120], person, today)

    def _record_cooked(self, day: date, recipe_uid: str | None, name: str, person: str, today: date) -> Meal | None:
        """Store the Nachtrag. The planned dish was not cooked then, so there are no leftovers of it: its
        Reste-Tag, unless it is over, is planned like any other day and returned."""
        with self._watch(week_start_of(day)):
            self.store.set_cooked(day, recipe_uid, name, person)
            plan = self.store.plan(week_start_of(day))
            planned = next((m for m in plan.meals if m.day == day), None) if plan else None
            rest = self.next_lunch(plan, day) if planned and not planned.leftovers else None
            if rest is None or not rest.leftovers or rest.day < today or planned.recipe_uid == recipe_uid:
                return None
            keep = {m.day: m for m in plan.meals if m.day != rest.day}
            plan.meals = self._plan(plan.week_start, keep=keep, exclude={recipe_uid} if recipe_uid else ())
            self.store.save_plan(plan)
            return next((m for m in plan.meals if m.day == rest.day), None)

    def _remove_cooked(self, day: date) -> None:
        with self._watch(week_start_of(day)):
            self.store.remove_cooked(day)

    # Paprika's meal planner ------------------------------------------------------
    #
    # Off unless switched on in the settings. Like Bring: only on a click, only this direction, and only
    # what changed since the last time (remembered per week in meta "paprika_plan:<Monday>").

    def paprika_plan_on(self) -> bool:
        return self.paprika is not None and self.store.meta("paprika_plan") == "1"

    def set_paprika_plan(self, on: bool) -> None:
        self.store.set_meta("paprika_plan", "1" if on else "")

    def _paprika_plan_changes(self, week_start: date) -> tuple[list[dict], dict]:
        """(entries to write, what Paprika then has: {day: {"uid", "recipe_uid", "name"}})."""
        sent = json.loads(self.store.meta(f"paprika_plan:{week_start.isoformat()}") or "{}")
        plan = self.eaten_plan(week_start)
        meals = plan.meals if plan and plan.status == "freigegeben" else []
        after = {
            m.day.isoformat(): {
                "uid": sent.get(m.day.isoformat(), {}).get("uid", ""),
                "recipe_uid": m.recipe_uid,
                "name": m.name,
            }
            for m in meals
            if not m.skipped and (m.recipe_uid or m.logged)
        }
        changed = [{"date": d, "deleted": False, **e} for d, e in after.items() if e != sent.get(d)]
        gone = [{"date": d, "deleted": True, **e} for d, e in sent.items() if d not in after]
        return changed + gone, after

    def paprika_plan_status(self, week_start: date) -> dict:
        entries = json.loads(self.store.meta(f"paprika_plan:{week_start.isoformat()}") or "{}")
        sent = any(e["name"] for e in entries.values())
        changes = self._paprika_plan_changes(week_start)[0] if self.paprika_plan_on() else []
        return {"an": self.paprika_plan_on(), "uebertragen": sent, "offen": len(changes)}

    def send_to_paprika_plan(self, week_start: date) -> int:
        """Write the approved week into Paprika's meal planner; returns how many entries changed."""
        if not self.paprika_plan_on():
            raise ValueError("Der Paprika-Plan ist in den Einstellungen nicht eingeschaltet.")
        changes, after = self._paprika_plan_changes(week_start)
        if changes:
            for e in changes:
                e["uid"] = e["uid"] or str(uuid.uuid4()).upper()
                if not e["deleted"]:
                    after[e["date"]]["uid"] = e["uid"]
            key = f"paprika_plan:{week_start.isoformat()}"
            # the ids are kept before sending: if the answer gets lost, the next try writes the same
            # entries again instead of a second set
            before = json.loads(self.store.meta(key) or "{}")
            for d, e in after.items():
                before.setdefault(d, {"uid": e["uid"], "recipe_uid": None, "name": ""})
            self.store.set_meta(key, json.dumps(before, ensure_ascii=False))
            with self._paprika_lock:
                self.paprika.save_meals(changes)
                self.store.set_meta(key, json.dumps(after, ensure_ascii=False))
                try:
                    self.paprika.notify()
                except PaprikaError:  # the entries are there; the apps find them at their next sync
                    log.warning("Paprika hat den Hinweis auf den neuen Plan nicht angenommen")
        return len(changes)

    def _set_status(self, week_start: date, status: str, person: str = "", notify: bool = True) -> WeekPlan:
        plan = self._require(week_start)
        before = plan.status
        plan.status = status  # type: ignore[assignment]
        self._save(plan)
        if status == "freigegeben" and not self.has_shopping(week_start) and self._planned(week_start):
            self.refresh_shopping(week_start)  # the first list comes with the approval
        if status == "freigegeben" and before != "freigegeben" and self.webhook_url and notify:
            days = ", ".join(
                f"{WEEKDAY_NAMES[m.day.weekday()][:2]} {m.name}" for m in plan.meals if m.recipe_uid and not m.skipped
            )
            payload = {
                "titel": "Tischlein",
                "nachricht": f"{person or 'Jemand'} hat die Woche ab {week_start:%d.%m.} freigegeben: {days}.",
                "art": "freigabe",
                "von": person,
                "woche": week_start.isoformat(),
            }
            self._post_async(payload)
        return plan

    def feedback(self, recipe_uid: str, verdict: Verdict) -> None:
        self.store.set_feedback(recipe_uid, verdict)

    def _require(self, week_start: date) -> WeekPlan:
        plan = self.store.plan(week_start)
        if plan is None:
            raise KeyError(f"Kein Plan für die Woche ab {week_start}")
        return plan

    def _notify(self, plan: WeekPlan) -> None:
        if not self.webhook_url:
            return
        body = json.dumps(
            {
                "titel": "Mahlzeit",
                "nachricht": f"Plan für die Woche ab {plan.week_start:%d.%m.} ist da",
                "woche": plan.week_start.isoformat(),
                "gerichte": [m.name for m in plan.meals],
            }
        ).encode()
        req = urllib.request.Request(self.webhook_url, body, {"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=5).close()
        except OSError:
            pass  # notification is best effort
