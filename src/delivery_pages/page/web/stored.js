// Keeps this delivery's page on the phone while it has something to answer, so that it opens without a signal too. The
// worker in worker/keeps.js opens it from there. Only the page, its own files and this delivery's data are kept.

import { MINE } from "./newer.js";
import { passes } from "./sending.js";
import { isSafe } from "./unsent.js";

const PREFIX = "delivery-pages ";
const LASTS = 14 * 24 * 3_600_000; // Since there was last a signal.
const AGAIN = 30_000;
const PATIENCE = 20_000;
const LATE = "not all of it has arrived yet";

const HERE = new URL("./", location.href).pathname;
const DATA = `${HERE}data.json`;
const NAME = PREFIX + HERE;
const files = document.getElementById("app").dataset.files?.split(" ").map((name) => new URL(name, import.meta.url).pathname) ?? [];
const TYPES = { js: "text/javascript", css: "text/css", svg: "image/svg+xml" };

let state = "unknown"; // Or "saving", "saved", "none", or what is missing, as { why }.
let text = null; // The data as last stored.
let at = 0;
let busy = false;

class Missing extends Error {}

/** One line for the reader, if there is something to answer. It says "saved" only after all of it has been read back. */
export function savedLine(answering) {
  if (state === "none" || (!answering.store && state !== "saved")) return null;
  if (state === "saved") return "Saved on this phone, so it works without signal.";
  if (state.why) return `Not saved on this phone: ${state.why}. Without a signal, keep this page open.`;
  return "Saving this on your phone, so that it works without signal…";
}

/** There is new data, so there is a signal. Says through `changed` when the line has to be drawn again. */
export async function keepCopy(answering, latest, changed) {
  const isWanted = answering.store;
  const isKnown = answering.may || !passes(answering.why_not); // Otherwise it may be wanted again in a moment.
  if (busy || (!isWanted && (!isKnown || state === "none"))) return;
  if (isWanted && latest === text && Date.now() - at < AGAIN) return;
  busy = true;
  const before = JSON.stringify(state);
  if (isWanted) {
    [text, at] = [latest, Date.now()];
    state = await save(latest).catch((error) => ({ why: reason(error) }));
  } else {
    text = null;
    await remove(HERE).catch(() => {});
    state = "none";
  }
  busy = false;
  if (JSON.stringify(state) !== before) changed();
}

function reason(error) {
  if (error instanceof Missing) return error.message;
  if (error.name === "QuotaExceededError") return "there is no room for it";
  return error.name === "SecurityError" ? "this browser doesn't allow it" : LATE;
}

async function save(latest) {
  if (!isPossible) throw new Missing("this browser doesn't allow it at this address");
  await swept;
  const store = await caches.open(NAME);
  const headers = { "Content-Type": "application/json", "Stored-At": new Date().toISOString() };
  await store.put(DATA, new Response(latest, { headers }));
  if (!(await isComplete())) await fetchAll(store);
  const registration = await navigator.serviceWorker.register("worker", { updateViaCache: "none" }).catch(() => {
    throw new Missing(LATE); // Browsers call a redirect or a wrong type by different names.
  });
  if (!(await isActive(registration))) throw new Missing("the part that opens it without signal didn't start");
  if (!(await isComplete())) throw new Missing("the browser didn't keep all of it");
  if (!isSafe()) throw new Missing("this browser can't keep your answers");
  return "saved";
}

const find = (path) => caches.match(path, { cacheName: NAME, ignoreVary: true });
const isMine = (html) => html.includes(`/web/${MINE}/app.js`);

async function isComplete() {
  const [data, page, ...rest] = await Promise.all([DATA, HERE, ...files].map(find));
  return Boolean(data && page && isMine(await page.text()) && rest.every(Boolean));
}

/** All of it has to come before any is stored. The page goes last, so that one never lacks its files. */
async function fetchAll(store) {
  const [page, ...rest] = await Promise.all([fetched(HERE, "text/html"), ...files.map((path) => fetched(path, TYPES[path.split(".").pop()]))]);
  const html = await page.clone().text();
  if (!isMine(html)) throw new Missing(/\/web\/[0-9a-f]{16}\/app\.js/.test(html) ? "there is another version of this page. Reload it first" : LATE);
  await Promise.all(files.map((path, n) => store.put(path, rest[n])));
  await store.put(HERE, page);
  const wanted = [DATA, HERE, ...files];
  for (const old of await store.keys()) if (!wanted.includes(new URL(old.url).pathname)) await store.delete(old);
}

/** A sign-in page, a redirect or an error is never stored in place of what was asked for. */
async function fetched(path, type) {
  const reply = await fetch(path, { redirect: "manual", signal: AbortSignal.timeout(PATIENCE) });
  if (reply.status !== 200 || !reply.headers.get("content-type")?.startsWith(type)) throw new Missing(LATE);
  return reply;
}

async function isActive(registration) {
  const worker = registration.installing ?? registration.waiting;
  if (!registration.active && worker) {
    await new Promise((resolve) => {
      worker.addEventListener("statechange", () => ["activated", "redundant"].includes(worker.state) && resolve());
      setTimeout(resolve, PATIENCE);
    });
  }
  return registration.active != null;
}

// --- What was stored ---

/** The data that was stored, and when, or null. */
export async function storedCopy() {
  try {
    await swept;
    const data = await find(DATA);
    return data ? { at: data.headers.get("stored-at"), text: await data.text() } : null;
  } catch {
    return null;
  }
}

async function remove(path) {
  await caches.delete(PREFIX + path);
  const registration = await navigator.serviceWorker.getRegistration(path);
  if (registration && new URL(registration.scope).pathname === path) await registration.unregister();
}

// Other sites under this host name have stores and workers too, so mind whose they are.
const root = files.length ? new URL("../../", location.href).pathname : HERE;
const isDelivery = (path) => path.startsWith(root) && /^[^/]+\/[^/]+\/$/.test(path.slice(root.length));

/** Takes away what any delivery here stored too long ago. */
async function sweep() {
  for (const name of await caches.keys()) {
    const path = name.slice(PREFIX.length);
    if (!name.startsWith(PREFIX) || !isDelivery(path)) continue;
    const data = await caches.match(`${path}data.json`, { cacheName: name });
    if (!(Date.now() - Date.parse(data?.headers.get("stored-at")) < LASTS)) await remove(path);
  }
}

/**
 * Has the server asked for each delivery's worker again, which may be the one that removes itself by now. Home does this,
 * because no worker sees it: one so faulty that its delivery doesn't open is replaced here. Chrome doesn't ask by itself then.
 */
async function renew() {
  for (const registration of await navigator.serviceWorker.getRegistrations()) {
    const { pathname } = new URL(registration.scope);
    const { active } = registration;
    if (isDelivery(pathname) && active?.scriptURL === `${registration.scope}worker`) registration.update().catch(() => {});
  }
}

const isPossible = globalThis.caches && navigator.serviceWorker;
const swept = isPossible ? sweep().catch(() => {}) : null;
if (isPossible && !files.length) renew().catch(() => {});
