// The testing screens: which revision, one question at a time, all of them, and what to tell the agent.
// Each has an address of its own after the #, so that the phone's Back goes back one.

import { button, go, heading, LIST, live, may, page, route, toAsk } from "./common.js";
import { h, patch, plural, shortWhen } from "./dom.js";
import { holdAgain, keepClear, leave, NOTE, put, noteSpots, question, spread, unsaved } from "./question.js";
import { mark, resultsPage, WIDE } from "./results.js";
import { send, sendSoon, WHY, writeFile } from "./sending.js";
import { copyButton, forgetCopy, notTaken, sent, waitingNote } from "./status.js";
import { savedLine } from "./stored.js";
import { clean, isConfirmed, items, message, noteLeft, noticedOn, onOf, revision, round, same } from "./testing.js";
import * as phone from "./unsent.js";

const FILE_EVERY = 30_000;
const REVISION = "[A-Za-z0-9][A-Za-z0-9._+\\/\\-]*( [A-Za-z0-9._+\\/\\-]+)*"; // As in rules.py.

const root = h("div", { id: "session" });
let shown = null; // The name of the screen that is drawn.
let seen = {}; // The revision each ask was about when last drawn.
let choosing = false;
let chosen = {}; // For a revision asked about, what the person picked but hasn't confirmed.
let fileTried = 0;
let noteText = null; // What stands above the screen, if it is the stored page.

export function setUp(app, given) {
  Object.assign(page, given, { refresh });
  app.after(root);
  WIDE.addEventListener("change", refresh);
}

export const isOpen = () => ["test", "results"].includes(route()[0]);

/** The address has changed. */
export function moved() {
  leave();
  send();
  choosing = false;
  chosen = {};
  forgetCopy();
  return refresh();
}

/** Draws the screen again, in place if it is the same one. Says whether one is open. */
export function refresh() {
  const open = isOpen() && page.data() != null;
  document.body.classList.toggle("testing", open);
  if (!open) {
    shown = null;
    seen = {};
    root.replaceChildren();
    keepClear();
    return false;
  }
  follow();
  const { name, kind, parts } = screen();
  const fresh = h("div", {}, parts);
  const note = page.storedNote(kind === "asking");
  if (note) fresh.querySelector(".top").after(note);
  noteSpots();
  root.className = `wrap ${kind ?? ""}`;
  if (name === shown) {
    const moves = noteText !== (note?.textContent ?? null);
    patch(root, fresh);
    noteText = note?.textContent ?? null;
    if (moves) holdAgain();
  } else {
    shown = name;
    noteText = note?.textContent ?? null;
    root.replaceChildren(...fresh.childNodes);
    scrollTo(0, 0);
    keepClear();
    root.querySelector("h1").focus({ preventScroll: true }); // So that a screen reader reads it.
  }
  return true;
}

/** If an ask goes on to a newer revision during a session, the answers stay with the one the person has. */
function follow() {
  for (const ask of round(page.data())) {
    const now = ask.guided.revision;
    const was = seen[ask.id];
    const { on } = phone.kept();
    if (was && now && was !== now && on[was] && !on[now]) phone.keep((all) => (all.on[now] = { on: on[was].on, moved: true }));
    seen[ask.id] = now;
  }
}

function screen() {
  const [where, a, b] = route();
  if (where === "results") return { name: "results", parts: [top(), resultsPage(page.data())] };
  if (!may(page.data())) return { name: "closed", parts: closed() };
  if (a === "on") return { name: `on ${b}`, parts: begin(b) };
  if (a === "list") return { name: "list", parts: review(b) };
  const list = live(a);
  const n = list.findIndex((i) => i.ask.id === a && i.q.id === b);
  if (n >= 0) {
    const rev = list[n].ask.guided.revision;
    if (rev && !phone.kept().on[rev]) return { name: `on ${rev}`, parts: begin(rev, true) };
    return { name: list[n].place, kind: "asking", parts: question(list, n, everyQuestion(list, list[n].place), shown !== list[n].place) };
  }
  const first = list.find((i) => !i.done && !isConfirmed(i.ask.guided.revision)) ?? list.find((i) => !i.done) ?? list[0];
  return a || !first ? { name: "gone", parts: gone() } : { name: "begin", parts: begin(first.ask.guided.revision) };
}

// --- Before and beside the questions ---

function firstOpen(list) {
  const next = list.find((i) => !i.done);
  return next ? toAsk(next) : LIST;
}

const top = (right) => h("div", { class: "top" }, h("a", { href: "#overview" }, "‹ Overview"), right);

function gone() {
  const text = "The agent has withdrawn this question, or it doesn't need asking any more.";
  return [top(h("a", { href: `#${LIST}` }, "All questions")), heading("Nothing to answer here"), h("p", {}, text), notTaken()];
}

function closed() {
  const { why_not } = page.data().answering;
  return [top(), heading("No answers can be given"), h("p", {}, WHY[why_not][0]), notTaken()];
}

/** Which revision the person has. `here` means that a question is waiting behind this. */
function begin(rev, here = false) {
  const d = page.data();
  const list = live();
  const known = rev && revision(d, rev);
  const now = rev && (chosen[rev] ?? onOf(rev, false));
  const pick = (name) => {
    chosen[rev] = revision(d, name)?.id ?? name;
    choosing = false;
    refresh();
  };
  const yes = () => {
    if (rev) phone.keep((all) => (all.on[rev] = { on: now }));
    if (here) refresh();
    else go(firstOpen(live()));
  };
  const use = (event) => {
    event.preventDefault();
    const name = event.target.elements.rev.value.trim();
    if (name) pick(name);
  };
  const toggle = () => {
    choosing = !choosing;
    refresh();
  };
  const others = d.revisions.filter((r) => !same(r.id, now)).slice(-4).reverse();
  const typing = { name: "rev", "aria-label": "What it shows", placeholder: "What it shows", autocomplete: "off", autocapitalize: "off", maxlength: "40", pattern: REVISION, title: "Letters, digits and . _ + / - with single spaces" };
  return [
    top(),
    heading(rev ? `Testing ${now}${known?.on ? ` on ${known.on}` : ""}` : "Before you start"),
    rev && h("p", { class: "mut" }, revision(d, now)?.title ?? "Not one the agent knows"),
    h(
      "section",
      { class: "card" },
      rev ? h("h2", {}, known?.on ? `Is that what's on ${known.on}?` : "Is that what you have?") : h("p", {}, "One question at a time. Stop whenever you like and carry on later."),
      known?.look && h("p", {}, `Where it shows: ${known.look}`),
      rev && now !== rev && h("p", { class: "mut" }, `You're asked about ${rev}. Answers about ${now} are kept apart, and the questions stay open.`),
      h("div", { class: "pair" }, button({ class: "big main", onclick: yes }, rev ? "Yes, start" : "Start"), rev && button({ class: "big", "aria-expanded": String(choosing), onclick: toggle }, "No, something else")),
      choosing &&
        h(
          "div",
          { class: "stack", "data-key": "others" },
          others.map((r) => button({ class: "big", "data-key": `rev ${r.id}`, onclick: () => pick(r.id) }, r.id, h("small", {}, r.title))),
          h("form", { class: "typed", "data-key": "other", onsubmit: use }, h("input", typing), h("button", { class: "big" }, "Use this")),
        ),
    ),
    h("p", { class: "mut", "data-key": "saved" }, saved(d), " Answers that can't be sent at once are kept here, and go when there is a signal and this page is open."),
    h(
      "section",
      { class: "card" },
      h("h2", {}, "What there is to test"),
      [...new Set(list.map((i) => i.ask))].map((ask) => {
        const other = ask.guided.revision !== rev && ask.guided.revision;
        const about = ` · ${plural(list.filter((i) => i.ask === ask).length, "question")}${other ? ` on ${other}` : ""}`;
        return h("div", { class: "found" }, h("div", {}, h("b", {}, ask.text), h("span", { class: "mut" }, about)), ask.guided.setup && h("div", { class: "mut" }, ask.guided.setup));
      }),
    ),
  ];
}

// --- Every question, and the end ---

function everyQuestion(list, place) {
  const line = (i) => {
    const typed = i.place !== place && unsaved(i);
    const note = i.place !== place && noteLeft(i);
    const marks = i.rows.map((row, n) => h("span", {}, row.name && `${row.name} `, mark(i.answers[n])));
    return h("a", { class: "line3", href: `#${toAsk(i)}`, "aria-current": i.place === place && "step" }, h("span", {}, i.q.text), h("span", { class: "marks" }, marks, typed && h("span", { class: "held" }, `Typed, not saved: ${typed}`), typeof note === "string" && h("span", { class: "held" }, `Note, not sent: ${note || "taken out"}`)));
  };
  return [...new Set(list.map((i) => i.ask))].map((ask) => h("section", { class: "card tight" }, h("h2", {}, ask.text), list.filter((i) => i.ask === ask).map(line)));
}

function review(also) {
  const d = page.data();
  const list = live(also);
  if (!list.length) return gone();
  const left = list.filter((i) => !i.done).length;
  const done = list.length - left;
  const begun = list.some((i) => i.answers.some(Boolean));
  const other = list.find((i) => i.on !== i.ask.guided.revision);
  const rest = list.filter((i) => !i.done && i.q.kind !== "ok" && i.on === i.ask.guided.revision);
  const skipRest = () => {
    for (const item of rest) {
      item.rows.forEach((row, n) => item.answers[n] || put(item, row, { missed: "skipped" }));
      spread(item);
    }
    send();
    refresh();
  };
  const revisions = [...new Set(list.filter((i) => i.on && i.answers.some(Boolean)).map((i) => i.on))];
  return [
    top(sent(list)),
    heading(left ? `${done} of ${list.length} answered` : "All answered"),
    left > 0 && h("p", { class: "mut" }, "The rest can wait. Your answers so far are kept."),
    other && h("p", { class: "mut" }, `These are about ${other.on}. You were asked about ${other.ask.guided.revision}, so the questions stay open until the agent decides.`),
    waitingNote(),
    notTaken(),
    left > 0 && button({ class: "big main wide1", "data-key": "carry on", onclick: () => go(firstOpen(list)) }, "Carry on"),
    begun && handOver(d, list, left),
    revisions.map((rev) => alsoNoticed(d, list, rev, revisions.length > 1)),
    h("div", { "data-key": "every" }, everyQuestion(list)),
    rest.length > 0 && begun && button({ class: "btn", "data-key": "rest", onclick: skipRest }, `I'm not testing the other ${rest.length}`),
  ];
}

/** Only once the server has every answer and note, and the file has them too. Until then, why not. */
function handOver(d, list, left) {
  const { file } = d.answering;
  if (phone.kept().waiting.length || !file) return null;
  const noted = list.find((i) => noteLeft(i) != null);
  if (noted) {
    const how = noted.q.kind === "ok" ? "It goes with a tap on Yes or No" : "It goes with an answer, and Not sure and Skip count too";
    const text = [`A note isn't sent yet. ${how}. Then you can copy for the agent. `, h("a", { href: `#${toAsk(noted)}` }, noted.q.text)];
    return h("div", { class: "note", "data-key": "hand over" }, text);
  }
  if (!file.current) {
    if (Date.now() - fileTried > FILE_EVERY) {
      fileTried = Date.now();
      writeFile().then(page.load);
    }
    return h("div", { class: "note", "data-key": "hand over" }, "Your answers are saved, but the file that the agent reads isn't up to date yet. The page is having it written again.");
  }
  const asks = [...new Set(list.map((i) => i.ask))].filter((a) => a.guided.read || a.guided.unread);
  const read = asks.length > 0 && !asks.some((a) => a.guided.unread) && asks.map((a) => a.guided.read).sort().at(-1);
  const text = message(d, list);
  return h(
    "section",
    { class: "card", "data-key": "hand over" },
    h("h2", {}, read ? "The agent has read this" : left ? "Stopping here?" : "Tell the agent"),
    h("p", {}, read ? `Read ${shortWhen(read)}. If you change an answer, copy this again.` : "Your answers are saved in a file. Copy this and paste it into the agent's chat."),
    h("pre", { class: "msg" }, text),
    copyButton("big wide1", text, "Copy for the agent"),
  );
}

/** One note for each revision. It shows what was sent before, because a new one takes its place. */
function alsoNoticed(d, list, rev, several) {
  const mine = noticedOn(d, rev).find((n) => !n.from_chat);
  const ask = mine?.ask ?? list.find((i) => i.on === rev && i.answers.some(Boolean)).ask.id;
  const write = (event) => {
    const note = clean(event.target.value);
    const answer = { ask, revision: rev, note };
    // Once sent, it can be changed but not taken back.
    if (note) phone.put(answer, { ask: d.asks.find((a) => a.id === ask)?.text ?? ask, q: "Anything else you noticed?", said: note });
    else phone.drop(phone.placeOf(answer));
    sendSoon();
    refresh();
  };
  const title = `Anything else you noticed${several ? ` on ${rev}` : ""}?`;
  return h(
    "section",
    { class: "card", "data-key": `noticed ${rev}` },
    h("label", { class: "why" }, h("h2", {}, title), h("textarea", { rows: "3", maxlength: NOTE, placeholder: "Something no question asked about", oninput: write }, mine?.note)),
  );
}

// --- On the overview ---

/** Whether the page will open without a signal. If it is the stored one, it says so already. */
export const saved = (d) => !page.storedNote() && savedLine(d.answering);

export function startButton(d) {
  const list = items(d);
  if (!list.length) return null;
  const done = list.filter((i) => i.done).length;
  const begun = done > 0 || list.some((i) => i.ask.guided.revision && isConfirmed(i.ask.guided.revision));
  const revisions = [...new Set(list.map((i) => i.on).filter(Boolean))].join(" and ");
  const label = !begun ? "Start testing" : done < list.length ? "Carry on testing" : "See your answers";
  const more = begun ? `${done} of ${list.length} answered` : [revisions, plural(list.length, "question")].filter(Boolean).join(" · ");
  const start = () => go(begun && list.every((i) => isConfirmed(i.ask.guided.revision)) ? firstOpen(list) : "test");
  return button({ class: "go", "data-key": "go", onclick: start }, h("b", {}, label), h("span", {}, more));
}

/** An ask's line in Needs you: how far it is, and where a tap goes. */
export function lineOf(d, ask) {
  const list = items(d).filter((i) => i.ask.id === ask.id);
  const done = list.filter((i) => i.done).length;
  const next = list.find((i) => !i.done) ?? list[0];
  return { text: `${plural(list.length, "question")}${done ? ` · ${done} answered` : ""}`, open: () => go(next ? toAsk(next) : LIST) };
}

/** In the sheet of a step with a guided ask. */
export function sheetButton(d, ask, close) {
  const list = items(d, { also: ask.id }).filter((i) => i.ask.id === ask.id);
  if (!list.length) return null;
  const next = list.find((i) => !i.done);
  const open = () => {
    close();
    go(next ? toAsk(next) : `${LIST}/${ask.id}`);
  };
  return button({ class: "go", "data-key": `answer ${ask.id}`, onclick: open }, h("b", {}, next ? "Answer" : "See your answers"), h("span", {}, plural(list.length, "question")));
}
