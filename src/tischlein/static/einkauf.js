// Einkaufsliste: abhaken auch ohne Netz (Warteschlange im Browser, wird nachgeholt) und live,
// wenn zwei gleichzeitig einkaufen (alle 5 Sekunden der Stand vom Server). Markup im Template.
// Der Zustand jedes Eintrags liegt hier zentral (items): Abgehaktes wandert so sofort nach
// "Im Wagen", und die Zähler rechnen sich selbst.
document.addEventListener("alpine:init", () => {
  const QUEUE = "tischlein-einkauf-warteschlange";
  const OFFLINE = "Keine Verbindung. Bitte noch einmal versuchen.";
  const json = (body) => ({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

  function readQueue() {
    try {
      return JSON.parse(localStorage.getItem(QUEUE) || "[]");
    } catch {
      return [];
    }
  }
  function writeQueue(q) {
    try {
      localStorage.setItem(QUEUE, JSON.stringify(q));
    } catch {
      /* private mode: then the change is only kept while the page is open */
    }
  }

  // The ticks as this phone last knew them, per list, with the page they were seen on (the server's
  // time of rendering it): a list opened again without a connection comes from the cache as it was
  // when it was loaded, and would show everything ticked since as open.
  const SEEN = "tischlein-einkauf-stand";
  function readSeen(which) {
    try {
      const seen = JSON.parse(localStorage.getItem(`${SEEN}:${which}`) || "null");
      return seen && typeof seen.page === "number" && seen.items ? seen : null;
    } catch {
      return null;
    }
  }

  // "Zwiebel, Milch, Brot +2 weitere"
  const names = (list) => (list.length > 4 ? `${list.slice(0, 3).join(", ")} +${list.length - 3} weitere` : list.join(", "));

  Alpine.data("shopping", (which, state, bring, rendered = 0) => ({
    // {id: {done, by, gone}}; gone = deleted here, kept until the page reloads so Rückgängig can bring it back
    items: Object.fromEntries(Object.entries(state).map(([id, s]) => [id, { ...s, gone: false }])),
    cartOpen: false, name: "", amount: "", error: "", busy: false,
    toast: { text: "", undo: null }, toastTimer: null,
    offline: !navigator.onLine, pending: readQueue().length, timer: null, changedAt: 0, bringSeq: 0, bringDirty: false,
    // {an, uebergeben, stand, neu, menge, weg}: handed over to Bring yet, and what changed since
    bring, bringBusy: false,

    get live() {
      return Object.values(this.items).filter((i) => !i.gone);
    },
    get total() {
      return this.live.length;
    },
    get left() {
      return this.live.filter((i) => !i.done).length;
    },
    get inCart() {
      return this.live.filter((i) => i.done).length;
    },
    shown(id, inCart) {
      const i = this.items[id];
      return !!i && !i.gone && i.done === inCart;
    },
    groupOpen(ids) {
      return ids.some((id) => this.shown(id, false));
    },

    // remember the ticks of this list for the next time it opens without a connection
    remember() {
      const items = Object.fromEntries(this.liveIds().map((id) => [id, { done: this.items[id].done, by: this.items[id].by || "" }]));
      try {
        localStorage.setItem(`${SEEN}:${which}`, JSON.stringify({ page: rendered, items }));
      } catch {
        /* private mode: then a reload without a connection shows the list as it was loaded */
      }
    },
    liveIds() {
      return Object.keys(this.items).filter((id) => !this.items[id].gone);
    },

    init() {
      // the same page again (from the cache, no connection), or an older one: show what this phone
      // saw on it since, and on top what still waits to be sent. A newer page knows better.
      const seen = readSeen(which);
      if (seen && seen.page >= rendered) {
        for (const [id, s] of Object.entries(seen.items)) {
          if (this.items[id]) Object.assign(this.items[id], { done: !!s.done, by: s.by || "" });
        }
      }
      for (const { id, done } of readQueue()) if (this.items[id]) this.items[id].done = done;
      addEventListener("online", () => { this.offline = false; this.sync(); });
      addEventListener("offline", () => (this.offline = true));
      document.addEventListener("visibilitychange", () => document.visibilityState === "visible" && this.sync());
      this.timer = setInterval(() => document.visibilityState === "visible" && this.sync(), 5000);
      this.sync();
    },

    say(text, undo = null) {
      clearTimeout(this.toastTimer);
      this.toast = { text, undo };
      this.toastTimer = setTimeout(() => (this.toast = { text: "", undo: null }), undo ? 8000 : 4000);
    },

    // one checkbox: send it, or queue it when there is no connection
    async toggle(id, done) {
      this.changedAt = Date.now();  // a poll that started before this must not undo it
      this.items[id].done = done;
      this.remember();
      try {
        const res = await fetch(`/api/einkauf/${id}/erledigt`, json({ erledigt: done }));
        if (res.ok) {
          const rest = readQueue().filter((x) => x.id !== id);  // an older offline tick is now outdated
          writeQueue(rest);
          this.pending = rest.length;
          this.items[id].by = (await res.json()).von;
          this.refreshBring();
          return;
        }
        if (res.status === 404) return;  // removed on another phone meanwhile
        throw new Error(String(res.status));
      } catch {
        const q = readQueue().filter((x) => x.id !== id);
        q.push({ id, done });
        writeQueue(q);
        this.pending = q.length;
        this.offline = true;
      }
    },

    async flush() {
      let q = readQueue();
      while (q.length) {
        const { id, done } = q[0];
        const res = await fetch(`/api/einkauf/${id}/erledigt`, json({ erledigt: done }));
        // a server error: try again later; anything else the server rejected (gone, invalid) is dropped,
        // so one bad entry never blocks the queue
        if (res.status >= 500) throw new Error(String(res.status));
        q = readQueue().filter((x) => !(x.id === id && x.done === done));
        writeQueue(q);
        this.pending = q.length;
      }
    },

    // queued changes first, then take over what the others ticked; a new or removed entry reloads
    async sync() {
      const started = Date.now();
      try {
        await this.flush().catch(() => {});  // still take over the others' ticks
        const res = await fetch(`/api/einkauf?woche=${which}`, { cache: "no-store", redirect: "error" });
        if (!res.ok) throw new Error(String(res.status));
        const rows = await res.json();
        this.offline = false;
        if (this.changedAt >= started) return;  // changed meanwhile: the next poll brings the full state
        const mine = new Set(Object.keys(this.items).filter((id) => !this.items[id].gone).map(Number));
        const typing = document.activeElement?.closest?.(".add-row");
        if (!typing && !this.toast.undo && (rows.length !== mine.size || rows.some((r) => !mine.has(r.id)))) {
          location.reload();
          return;
        }
        const queued = new Set(readQueue().map((x) => x.id));
        for (const r of rows) {
          const item = this.items[r.id];
          if (!item || queued.has(r.id)) continue;
          item.done = !!r.done;
          item.by = r.done_by || "";
        }
        this.remember();
        await this.refreshBring();
      } catch {
        this.offline = !navigator.onLine || this.pending > 0 || this.offline;
      }
    },

    async add() {
      this.error = "";
      this.busy = true;
      let res;
      try {
        res = await fetch(`/api/einkauf/${which}/eintrag`, json({ name: this.name, menge: this.amount }));
      } catch {
        this.busy = false;
        this.error = OFFLINE;
        return;
      }
      if (!res.ok) {
        this.busy = false;
        this.error = (await res.json().catch(() => ({}))).detail || "Konnte nicht speichern.";
        return;
      }
      location.reload();
    },

    async allDone(done) {
      this.$root.querySelectorAll("details[open]").forEach((d) => d.removeAttribute("open"));
      const res = await fetch(`/api/einkauf/${which}/alle-erledigt`, json({ erledigt: done })).catch(() => null);
      if (res && res.ok) location.reload();
      else this.error = OFFLINE;
    },

    // delete now, keep the entries for Rückgängig
    async removeDone() {
      this.changedAt = Date.now();
      const res = await fetch(`/api/einkauf/${which}/erledigte-entfernen`, { method: "POST" }).catch(() => null);
      if (!res || !res.ok) return (this.error = OFFLINE);
      const removed = (await res.json()).eintraege || [];
      if (!removed.length) return this.say("Nichts zu entfernen.");
      for (const r of removed) if (this.items[r.id]) this.items[r.id].gone = true;
      this.refreshBring();
      this.say(`${removed.length} ${removed.length === 1 ? "Eintrag" : "Einträge"} entfernt`, removed);
    },

    async remove(id) {
      this.changedAt = Date.now();
      const res = await fetch(`/api/einkauf/${id}/loeschen`, { method: "POST" }).catch(() => null);
      if (!res || !res.ok) return (this.error = OFFLINE);
      const removed = (await res.json()).eintraege || [];
      this.items[id].gone = true;
      this.refreshBring();
      this.say(removed.length ? `${removed[0].name} gelöscht` : "Gelöscht", removed.length ? removed : null);
    },

    async undo() {
      const rows = this.toast.undo;
      if (!rows) return;
      this.changedAt = Date.now();
      const res = await fetch(`/api/einkauf/${which}/wiederherstellen`, json({ eintraege: rows })).catch(() => null);
      if (!res || !res.ok) return this.say("Konnte nicht wiederherstellen.");
      if (!(await res.json()).wiederhergestellt) return location.reload();  // gone meanwhile elsewhere: show what is
      for (const r of rows) if (this.items[r.id]) Object.assign(this.items[r.id], { gone: false, done: !!r.done, by: r.done_by || "" });
      this.refreshBring();
      this.say("Wiederhergestellt");
    },

    // Bring: something to send? Before the first handover the open items, after it the difference
    bringOpen() {
      const b = this.bring;
      return b.uebergeben ? b.neu.length + b.menge.length + b.weg.length > 0 : this.left > 0;
    },
    bringText() {
      const b = this.bring;
      if (!b.uebergeben) return "Noch nicht in Bring.";
      if (!this.bringOpen()) return `In Bring${b.stand ? " · Stand " + b.stand : ""}`;
      const parts = [];
      if (b.neu.length) parts.push(`neu: ${names(b.neu)}`);
      if (b.menge.length) parts.push(`andere Menge: ${names(b.menge)}`);
      if (b.weg.length) parts.push(`weg: ${names(b.weg)}`);
      return `Seit der Übergabe an Bring:\n${parts.join("\n")}`;
    },
    async refreshBring() {
      if (!this.bring.an) return;
      if (this.bringBusy) {  // handing over: ask again once that is done, the list may change meanwhile
        this.bringDirty = true;
        return;
      }
      const seq = ++this.bringSeq;  // an older answer must not overwrite a newer one (e.g. toBring's)
      const res = await fetch(`/api/einkauf/${which}/bring`, { cache: "no-store", redirect: "error" }).catch(() => null);
      if (!res || !res.ok) return;
      const status = await res.json();
      if (seq === this.bringSeq) this.bring = status;
    },
    // hand the open items (or what changed since) over to Bring; Home Assistant puts them there
    async toBring() {
      this.bringBusy = true;
      this.error = "";
      this.bringDirty = false;
      const res = await fetch(`/api/einkauf/${which}/bring`, { method: "POST" }).catch(() => null);
      const status = res && res.ok ? await res.json().catch(() => null) : null;
      this.bringBusy = false;
      if (!res) this.error = OFFLINE;
      else if (!res.ok) this.error = (await res.json().catch(() => ({}))).detail || "Konnte nicht senden.";
      else if (status) {
        this.bringSeq++;  // only a handover that went through outdates a refresh still on its way
        this.bring = status;
        this.say("Bring ist auf dem Stand der Liste.");
      }
      if (this.bringDirty) {
        this.bringDirty = false;
        this.refreshBring();
      }
    },

    // the open items as text for the share sheet (Erinnerungen, Bring, Nachrichten) or the clipboard
    async share(title) {
      const lines = [title, ""];
      for (const group of this.$root.querySelectorAll(".shop-group")) {
        const open = [...group.querySelectorAll("li[data-id]")].filter((li) => this.shown(li.dataset.id, false));
        if (!open.length) continue;
        lines.push(group.querySelector("h3").textContent.trim());
        for (const li of open) {
          const amount = li.querySelector(".shop-amount")?.textContent.trim();
          lines.push(`- ${li.querySelector(".shop-name").textContent.trim()}${amount ? " " + amount : ""}`);
        }
        lines.push("");
      }
      const text = lines.join("\n").trim();
      try {
        if (navigator.share) await navigator.share({ title, text });
        else {
          await navigator.clipboard.writeText(text);
          this.say("Liste kopiert.");
        }
      } catch {
        /* share sheet closed */
      }
    },
  }));
});
