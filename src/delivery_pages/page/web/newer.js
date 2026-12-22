// Notices that the server has another version of the page than the one that runs here, and loads that when it disturbs nobody.

import { h } from "./dom.js";

export const MINE = import.meta.url.match(/\/web\/([0-9a-f]{16})\/[^/]*$/)?.[1]; // None in a page from before versions had addresses.
const KEY = `delivery-pages.reloaded ${location.pathname}`;

const PLACE = `delivery-pages.place ${location.pathname}`;

let place = () => null; // Where the reader is, for the page that comes next.

function reload() {
  try {
    sessionStorage.setItem(PLACE, JSON.stringify(place()));
  } catch {} // The new page starts at the top.
  location.reload();
}

/** Where the reader was, if this page was loaded in place of an older one. It is told once. */
export function placeBefore() {
  try {
    const was = JSON.parse(sessionStorage.getItem(PLACE));
    sessionStorage.removeItem(PLACE);
    return was;
  } catch {
    return null;
  }
}

const words = h("span");
const button = h("button", { type: "button", class: "btn", "data-key": "reload", onclick: reload }, "Reload");
const line = h("p", { class: "note newer" }, words, button);

/** The versions this tab has reloaded itself for. Each gets one try, so a page that comes back old can't go round and round. */
function tried() {
  return JSON.parse(sessionStorage.getItem(KEY)) ?? [];
}

function mayTry(version) {
  try {
    if (tried().includes(version)) return false;
    sessionStorage.setItem(KEY, JSON.stringify([...tried(), version]));
    return tried().includes(version);
  } catch {
    return false; // It couldn't remember having tried.
  }
}

/**
 * Compares with the server's version. Reloads if `atRest`, and otherwise shows a line in `parent` with a button for it. The
 * button stays away while a reload would lose something. Returns "reloading", or "told" the first time that the line shows.
 */
export function compare(version, { atRest, loses, parent, whereNow }) {
  place = whereNow;
  if (!version || version === MINE) {
    line.remove();
    return null;
  }
  if (atRest && !loses && mayTry(version)) {
    reload();
    return "reloading";
  }
  const text = loses ? "There is a new version of this page. Reload it once your answers are sent. " : "There is a new version of this page. ";
  if (words.textContent !== text) words.textContent = text;
  button.hidden = loses;
  const isNew = !line.isConnected;
  if (line.parentElement !== parent) parent.prepend(line);
  return isNew ? "told" : null;
}
