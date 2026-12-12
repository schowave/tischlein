// A new release on the server: the open page still runs the old one. Ask /healthz now and then
// (every 10 minutes and when the page comes back to the front) and offer to reload.
// After an update the page names the new version once and links to "Was ist neu".
(() => {
  const running = document.documentElement.dataset.version;
  const toast = document.getElementById("update-toast");
  if (!running || !toast) return;
  const text = document.getElementById("update-text");
  const reload = document.getElementById("update-reload");
  const news = document.getElementById("update-news");
  const KEY = "tischlein-version";

  function show(message, offerReload) {
    text.textContent = message;
    reload.hidden = !offerReload;
    news.hidden = offerReload;
    toast.hidden = false;
  }

  let seen;
  try {
    seen = localStorage.getItem(KEY);
    localStorage.setItem(KEY, running);
  } catch {
    seen = null; // private mode: no hint after an update, the reload offer still works
  }
  if (seen && seen !== running) show(`Tischlein ist jetzt auf Version ${running}.`, false);

  let offered = false;
  async function check() {
    if (offered || document.hidden || !navigator.onLine) return;
    try {
      const res = await fetch("/healthz", { cache: "no-store", credentials: "same-origin" });
      if (!res.ok || res.redirected) return; // signed out of Cloudflare Access or restarting: ask later
      const { version } = await res.json();
      if (version && version !== running) {
        offered = true;
        show(`Version ${version} ist da.`, true);
      }
    } catch {
      // offline or mid-update: ask again later
    }
  }

  reload.addEventListener("click", () => location.reload());
  document.getElementById("update-close").addEventListener("click", () => (toast.hidden = true));
  document.addEventListener("visibilitychange", check);
  setInterval(check, 10 * 60 * 1000);
  check();
})();
