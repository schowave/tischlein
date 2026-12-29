// Formulare mit data-stay schicken im Hintergrund ab und tauschen nur den Seiteninhalt aus:
// keine neu geladene Seite, kein Sprung nach oben, der Fokus bleibt beim gedrückten Knopf.
// Ohne JavaScript (oder bei einem Fehler) läuft das Formular ganz normal.
(() => {
  const main = () => document.querySelector("main .col");

  // The note after a change ("Chili auf Donnerstag verschoben · Rückgängig") goes after a while;
  // "meldung=1" leaves the address, so a reload does not show it again.
  function settleToast() {
    const url = new URL(location.href);
    if (url.searchParams.has("meldung") || url.searchParams.has("gelernt")) {
      url.searchParams.delete("meldung");
      url.searchParams.delete("gelernt");
      history.replaceState(null, "", url.pathname + url.search + url.hash);
    }
    const toast = document.querySelector("[data-toast]");
    if (toast) setTimeout(() => toast.classList.add("is-gone"), 8000);
  }

  // A change the server refused: say why in the same place, instead of reloading silently.
  function showError(text) {
    document.querySelector("[data-toast]")?.remove();
    const toast = document.createElement("div");
    toast.className = "toast is-error";
    toast.setAttribute("role", "alert");
    toast.dataset.toast = "";
    const line = document.createElement("span");
    line.textContent = text || "Das hat nicht geklappt. Bitte noch einmal versuchen.";
    const close = document.createElement("button");
    close.type = "button";
    close.className = "toast-close";
    close.dataset.toastClose = "";
    close.setAttribute("aria-label", "Meldung schließen");
    close.innerHTML = '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><path d="m4.5 4.5 7 7m0-7-7 7"/></svg>';
    toast.append(line, close);
    document.body.appendChild(toast);
    setTimeout(() => toast.classList.add("is-gone"), 8000);
  }

  settleToast();

  // the X on a note closes it right away
  document.addEventListener("click", (e) => {
    if (e.target.closest("[data-toast-close]")) e.target.closest("[data-toast]")?.classList.add("is-gone");
  });

  // where the focus was, so it can come back after the swap: the day and the button's text
  function focusKey(el) {
    const day = el?.closest?.("[id]")?.id;
    return el && day ? { day, label: el.getAttribute("aria-label") || el.textContent.trim() } : null;
  }
  function restoreFocus(key) {
    if (!key) return;
    const scope = document.getElementById(key.day) || document.getElementById("inhalt");
    const match = [...(scope?.querySelectorAll("button, summary, a") || [])].find(
      (b) => (b.getAttribute("aria-label") || b.textContent.trim()) === key.label,
    );
    // the button is gone after its click (Woche freigeben, a rating): stay in that part of the page
    const place = match || scope?.querySelector("a, button, summary") || scope;
    place?.focus({ preventScroll: true });
  }

  document.addEventListener("submit", async (e) => {
    const form = e.target;
    if (e.defaultPrevented || !form.matches("form[data-stay]") || !main()) return;
    e.preventDefault();
    const button = e.submitter;
    const key = focusKey(button || document.activeElement);
    const y = window.scrollY;
    form.querySelectorAll("button").forEach((b) => (b.disabled = true));
    const body = new FormData(form);
    if (button?.name) body.append(button.name, button.value);
    let res;
    try {
      res = await fetch(form.action, { method: "POST", body, credentials: "same-origin" });
    } catch {
      form.removeAttribute("data-stay");
      form.submit();  // nothing arrived: the plain way, as without JavaScript
      return;
    }
    if (res.status >= 400 && res.status < 500) {
      const detail = (await res.json().catch(() => ({}))).detail;
      form.querySelectorAll("button").forEach((b) => (b.disabled = false));
      form.closest("details")?.removeAttribute("open");
      showError(typeof detail === "string" ? detail : "");
      return;
    }
    try {
      if (!res.ok || !res.headers.get("content-type")?.includes("text/html")) throw new Error(String(res.status));
      const doc = new DOMParser().parseFromString(await res.text(), "text/html");
      const fresh = doc.querySelector("main .col");
      if (!fresh) throw new Error("no content");
      // folded parts with an id ("Einzeln bewerten") stay as they were
      const open = [...main().querySelectorAll("details[id][open]")].map((d) => d.id);
      main().replaceWith(fresh);
      for (const id of open) document.getElementById(id)?.setAttribute("open", "");
      const url = new URL(res.url);
      url.hash = "";
      history.replaceState(null, "", url.pathname + url.search);
      document.title = doc.title;
      window.scrollTo(0, y);
      restoreFocus(key);
      settleToast();
    } catch {
      location.reload();  // the server has done it already: show its state instead of sending twice
    }
  });
})();
