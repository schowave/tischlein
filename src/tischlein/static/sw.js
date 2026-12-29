// Service worker: only so the shopping list and the dish being cooked open without signal.
// The list page: network first, the last good copy (of the last week opened) as fallback. Its data (/api/einkauf) is never
// answered from a cache, so the page knows it is offline and keeps ticks in its own queue.
// Static files: from the cache, refreshed in the background; an older ?v= copy is dropped.
const CACHE = "tischlein";

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) =>
  e.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  ),
);

// any other page without signal: say so, with a way to what does open
const OFFLINE = `<!doctype html><html lang="de"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark"><title>Offline · Tischlein</title>
<body style="font: 16px/24px system-ui, sans-serif; max-width: 34rem; margin: 4rem auto; padding: 0 1rem">
<h1 style="font-size: 1.5rem">Gerade kein Netz</h1><p>Die zuletzt geöffnete Einkaufsliste und Gerichte, die ihr schon zum Kochen geöffnet habt, gehen trotzdem auf.</p>
<p><a href="/einkauf">Zur Einkaufsliste</a></p><p><a href="">Noch einmal versuchen</a></p>`;
const offlinePage = () => new Response(OFFLINE, { status: 503, headers: { "Content-Type": "text/html; charset=utf-8" } });
const KEEP_DISHES = 10;

const cacheable = (res) => res && res.ok && res.type === "basic" && !res.redirected;

async function store(cache, req, res) {
  const url = new URL(req.url);
  for (const old of await cache.keys()) {
    const o = new URL(old.url);
    if (o.pathname === url.pathname && o.search !== url.search) await cache.delete(old);
  }
  await cache.put(req, res);
}

// the dishes opened last; older ones make room
async function trimDishes() {
  const cache = await caches.open(CACHE);
  const dishes = (await cache.keys()).filter((r) => new URL(r.url).pathname.startsWith("/kochen/"));
  for (const old of dishes.slice(0, Math.max(0, dishes.length - KEEP_DISHES))) await cache.delete(old);
}

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== location.origin) return;

  if (url.pathname === "/einkauf" || url.pathname.startsWith("/kochen/")) {
    e.respondWith(
      fetch(req)
        .then((res) => {
          if (cacheable(res)) {
            const copy = res.clone();
            e.waitUntil(caches.open(CACHE).then((c) => store(c, req, copy)).then(trimDishes));
          }
          return res;
        })
        .catch(async () =>
          // the list also from a link without the week ("/einkauf"): the last one opened
          (await caches.match(req, { ignoreSearch: url.pathname === "/einkauf" && !url.search })) ||
          (req.mode === "navigate" ? offlinePage() : Response.error()),
        ),
    );
  } else if (req.mode === "navigate") {
    e.respondWith(fetch(req).catch(offlinePage));
  } else if (url.pathname.startsWith("/static/")) {
    e.respondWith(
      caches.open(CACHE).then((c) =>
        c.match(req).then((hit) => {
          const fresh = fetch(req)
            .then((res) => {
              if (cacheable(res)) store(c, req, res.clone());
              return res;
            })
            .catch(() => hit || Response.error());
          return hit || fresh;
        }),
      ),
    );
  }
});
