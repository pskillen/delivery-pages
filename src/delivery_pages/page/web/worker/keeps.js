// Opens one delivery without a signal, from what stored.js has kept. It keeps nothing itself, and leaves all else alone.
// The server gives it out at `<repo>/<slug>/worker`, so it only ever sees the pages of that delivery.

const HERE = new URL(registration.scope).pathname;
const WEB = new URL("../../web/", registration.scope).pathname;
const STORE = { cacheName: `delivery-pages ${HERE}`, ignoreVary: true }; // As in stored.js, like the two below.
const LASTS = 14 * 24 * 3_600_000;
const PATIENCE = 8000; // A weak signal may let a request hang for minutes.

addEventListener("install", () => skipWaiting()); // So that a mended worker takes over from a faulty one at once.

addEventListener("fetch", (event) => {
  const { method, mode, url } = event.request;
  const { origin, pathname } = new URL(url);
  if (method !== "GET" || origin !== location.origin) return;
  if (mode === "navigate" && pathname === HERE) event.respondWith(page(event.request));
  else if (pathname.startsWith(WEB)) event.respondWith(own(event.request));
});

/** Whatever the network answers is right, also a sign-in or an error. Only if it doesn't answer is the stored page used. */
async function page(request) {
  const live = fetch(request);
  live.catch(() => {});
  const late = new Promise((resolve) => setTimeout(resolve, PATIENCE));
  const reply = await Promise.race([live, late]).catch(() => null);
  return reply ?? (await stored()) ?? live;
}

async function stored() {
  try {
    const data = await caches.match(`${HERE}data.json`, STORE);
    if (!(Date.now() - Date.parse(data?.headers.get("stored-at")) < LASTS)) return null;
    return await caches.match(HERE, STORE);
  } catch {
    return null;
  }
}

/** Their address changes with what is in them, so a stored one is never old. */
async function own(request) {
  const kept = await caches.match(request, STORE).catch(() => null);
  return kept ?? fetch(request);
}
