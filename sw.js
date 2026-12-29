const CACHE = "go3d-stats-v4";
const SHELL = ["./", "./index.html", "./manifest.json", "./icons/icon-192.png", "./icons/icon-512.png"];

function isDataJson(url) {
  const localData = url.pathname.includes("/data/") && url.pathname.endsWith(".json");
  const rawGithubData = url.hostname === "raw.githubusercontent.com"
    && url.pathname.includes("/Go3d-stats/")
    && url.pathname.includes("/data/")
    && url.pathname.endsWith(".json");
  return localData || rawGithubData;
}

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (isDataJson(url)) {
    event.respondWith(
      fetch(event.request, { cache: "no-store" }).then((res) => res).catch(() => {
        return new Response(JSON.stringify({ error: "offline" }), {
          status: 503,
          headers: { "Content-Type": "application/json", "Cache-Control": "no-store" },
        });
      })
    );
    return;
  }
  const networkFirst = url.pathname.endsWith("/")
    || url.pathname.endsWith("/index.html")
    || url.pathname.endsWith("/sw.js");
  if (networkFirst) {
    event.respondWith(
      fetch(event.request).then((res) => {
        const copy = res.clone();
        caches.open(CACHE).then((cache) => cache.put(event.request, copy)).catch(() => {});
        return res;
      }).catch(() => caches.match(event.request))
    );
    return;
  }
  event.respondWith(
    caches.match(event.request).then((cached) => cached || fetch(event.request))
  );
});
