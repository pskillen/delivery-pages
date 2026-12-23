// Fetches what the server knows, draws it, and draws it again when it changes without moving what the reader sees.

import { may } from "./common.js";
import { diagram, pill, STATUS } from "./diagram.js";
import { h, patch, plural, shortWhen, when } from "./dom.js";
import { groupedBy, groups, pickers } from "./home.js";
import { foldsDone, startsOpen, stepsIn } from "./layout.js";
import { compare, placeBefore } from "./newer.js";
import { holdAgain } from "./question.js";
import { resultsCard } from "./results.js";
import { answeredBefore, cut, isBusy, isSignIn, loaded, setUp } from "./sending.js";
import * as session from "./session.js";
import { keepCopy, storedCopy } from "./stored.js";
import { docRow, stepSheet } from "./sheet.js";
import { lost, notTaken, tell, waitingNote } from "./status.js";
import { isSafe, kept as onThisPhone } from "./unsent.js";

const ASK_EVERY = 3000;
const STILL_LOOKING_EVERY = 5 * 60_000;
const SHOWN_UPDATES = 3;
const TABS = { overview: "Overview", phases: "Phases", documents: "Documents", notes: "Notes" };

const app = document.getElementById("app");
const isHome = app.dataset.page === "home";
const said = h("p", { class: "sr", role: "status" });
const sheet = h("div");
const dialog = h("dialog", { "aria-labelledby": "sheet-title" }, sheet);
document.body.append(dialog, said);

let data = null;
let text = ""; // `data` as it came, to tell whether anything has changed.
let trouble = null; // Why what is shown may be out of date.
let storedAt = null; // When it was stored on this phone, if that is where it comes from.
let failures = 0;
let drawnTimely = "";
let redrawLines = () => {};
let signedOut = false;

// What the reader has done. `opened` is kept for when they come back from a document.
const KEEP = `delivery-pages.opened ${location.pathname}`;
const reader = { opened: remembered(), listed: {}, key: false, updates: false, kind: "All", phase: "", sheet: null };

function remembered() {
  try {
    return JSON.parse(sessionStorage.getItem(KEEP)) ?? {};
  } catch {
    return {};
  }
}

function remember() {
  try {
    sessionStorage.setItem(KEEP, JSON.stringify(reader.opened));
  } catch {} // No storage: phases fold again after a visit to a document.
}

// --- Keeping up to date ---

const PATIENCE = 20_000;
const SHORT_PATIENCE = 8000; // When there is something stored to show instead.
let loading = Promise.resolve();

/** One at a time, so that older data can't take the place of newer. */
const load = () => (loading = loading.then(loadNow, loadNow));

async function loadNow() {
  const before = isHome ? [] : answeredBefore();
  const stored = data || isHome ? null : await storedCopy();
  try {
    // A proxy whose sign-in has ended redirects to it, which would otherwise look like having no signal.
    const signal = AbortSignal.timeout(stored ? SHORT_PATIENCE : PATIENCE);
    const answer = await fetch("data.json", { cache: "no-cache", redirect: "manual", signal }).catch((error) => {
      if (stored) showStored(stored); // Only without a signal. A sign-in or an error is an answer too.
      throw error;
    });
    signedOut = isSignIn(answer);
    if (signedOut) {
      trouble = "Your sign-in has ended, so this may be out of date.";
      cut("sign-in");
    } else if (answer.status === 404) {
      trouble = "This delivery's record has gone. This is how it last stood.";
    } else if (answer.status === 503 && answer.headers.get("content-type")?.startsWith("text/plain")) {
      trouble = `${(await answer.text()).trim()} This is how it last stood.`; // Said by this server, not a proxy.
    } else if (!answer.ok) {
      throw new Error(`The server answered ${answer.status}`);
    } else {
      const latest = await answer.text();
      const { page, ...parsed } = JSON.parse(latest);
      if (isReplaced(page)) return; // Before anything is made of data that may be for another version.
      const first = !data;
      const isLive = first || storedAt != null; // For the first time.
      const changed = latest !== text && (first || JSON.stringify(parsed) !== JSON.stringify(data));
      failures = 0;
      trouble = storedAt = null;
      if (changed && !first) keepOpen();
      data = parsed;
      text = latest;
      if (!isHome) loaded(data.answering, before, (answer) => lost(data, answer));
      if (!isHome) keepCopy(data.answering, latest, showSaved);
      if (first) drawFirst();
      else if (changed || before.length) draw();
      if (changed && !first && !session.isOpen()) said.textContent = "The page has been updated.";
      if (isLive) look();
    }
  } catch {
    failures += 1;
    cut("no-signal");
    if (storedAt) trouble = "No signal, or the server can't be reached.";
    else if (failures > 1) trouble = "Can't reach the server, so this may be out of date. If this stays, reload the page.";
  }
  if (timely() !== drawnTimely) draw();
}

/** Changes that one line, so that text selected elsewhere stays so. */
function showSaved() {
  const line = !session.isOpen() && app.querySelector("[data-key='saved']");
  if (line) line.textContent = session.saved(data) || "";
  else draw();
}

/** Also puts back what was on show, if this page was loaded in place of an older one. */
function drawFirst() {
  const was = placeBefore();
  if (was) Object.assign(reader, was.reader);
  draw();
  if (was) scrollTo(0, was.scroll);
}

function showStored({ at, text: latest }) {
  data = JSON.parse(latest);
  storedAt = at;
  trouble = "No signal, or the server can't be reached.";
  drawFirst();
}

/** What a newer page that takes this one's place has to know to look the same. */
function whereNow() {
  const { listed, key, updates, kind, phase } = reader;
  return { scroll: scrollY, reader: { listed, key, updates, kind, phase } };
}

/** Whether a newer page is on its way in. If it would disturb the reader, a line says that there is one. */
function isReplaced(version) {
  if (isBusy()) return false; // An answer is on its way. The next time will do.
  const { waiting, drafts } = onThisPhone();
  const hasTyped = Object.keys(drafts).length > 0;
  const isPicking = isHome && document.activeElement?.matches("select");
  const isBusyHere = dialog.open || isPicking || (!isHome && session.isOpen()) || !getSelection().isCollapsed; // All typing is in a session.
  const atRest = !data || !(hasTyped || isBusyHere); // Without data there is nothing on show yet.
  const loses = !isSafe() && (hasTyped || waiting.length > 0);
  const outcome = compare(version, { atRest, loses, parent: dialog.open ? dialog : document.body, whereNow });
  if (outcome === "told") {
    said.textContent = "There is a new version of this page.";
    holdAgain();
  }
  return outcome === "reloading";
}

/** What the reader can see open stays open, even if the news is that a phase has finished or has another step. */
function keepOpen() {
  if (isHome || document.hidden) return;
  for (const phase of data.phases) {
    if (startsOpen(phase, stepsIn(data, phase))) {
      reader.opened[phase.id] ??= true;
      reader.listed[phase.id] ??= true;
    }
    keepSteps(phase);
  }
}

/** In a phase that is open and shows its finished steps, they stay on show. */
function keepSteps(phase) {
  if (reader.opened[phase.id] && !foldsDone(stepsIn(data, phase))) reader.opened[`${phase.id}:done`] = true;
}

let lastLook = 0;
function look() {
  if (isHome || !data || document.hidden) return;
  lastLook = Date.now();
  fetch("looked", { method: "POST" }).catch(() => {});
}

let timer;
async function keepAsking() {
  clearTimeout(timer);
  if (document.hidden) return;
  await load();
  if (Date.now() - lastLook > STILL_LOOKING_EVERY) look();
  clearTimeout(timer);
  if (data && !isHome && location.hash === "#documents") askForOthers();
  timer = setTimeout(keepAsking, ASK_EVERY);
}
document.addEventListener("visibilitychange", keepAsking);

// --- Drawing ---

function draw() {
  drawnTimely = timely();
  if (isHome) return drawHome();
  if (session.refresh()) return;
  const place = whereIsTheReader();
  const parts = !data ? showNotes() : deliveryPage();
  app.replaceChildren(...parts.flat(Infinity).filter(Boolean));
  redrawLines();
  fillSheet();
  returnTo(place);
}

/** Keeps the elements that are there, so that a list the reader has open to choose from stays open. */
function drawHome() {
  const place = whereIsTheReader();
  patch(app, h("div", {}, data ? homePage() : showNotes()));
  returnTo(place, usualMove);
}

/** After a choice the rows go anywhere, so what stays where it is are the lists to choose from. */
function drawChoice() {
  const { top } = app.querySelector("[data-key='pickers']").getBoundingClientRect();
  drawHome();
  scrollBy(0, app.querySelector("[data-key='pickers']").getBoundingClientRect().top - top);
}

/** The things on show that may be found again, where they are, and what has the focus. */
function whereIsTheReader() {
  const focus = document.activeElement?.closest("[data-key]")?.dataset.key;
  if (scrollY === 0) return { focus };
  const below = document.querySelector("nav")?.getBoundingClientRect().bottom ?? 0;
  const anchors = [];
  for (const element of app.querySelectorAll("[data-key]")) {
    const { top } = element.getBoundingClientRect();
    if (top >= below && top < innerHeight) anchors.push([element.dataset.key, top]);
  }
  return { focus, anchors, scroll: scrollY };
}

/** `pick` says which of the ways that things have moved to undo. */
function returnTo({ focus, anchors, scroll }, pick = (moves) => moves[0]) {
  const find = (key) => app.querySelector(`[data-key="${CSS.escape(key)}"]`);
  if (scroll != null) scrollTo(0, scroll);
  const moves = (anchors ?? []).flatMap(([key, top]) => {
    const element = find(key);
    return element ? [element.getBoundingClientRect().top - top] : [];
  });
  if (moves.length) scrollBy(0, pick(moves));
  if (focus && !dialog.open) find(focus)?.focus({ preventScroll: true });
}

/** How far most rows have moved. One that has a new place in the list must not take the reader along. */
function usualMove(moves) {
  const alike = (move) => moves.filter((other) => Math.abs(other - move) < 1).length;
  return moves.toSorted((a, b) => alike(b) - alike(a) || Math.abs(a) - Math.abs(b))[0];
}

function change(what) {
  Object.assign(reader, what);
  draw();
}

function open(key, on) {
  reader.opened[key] = on;
  if (!on) delete reader.opened[`${key}:done`]; // Opened again, it starts as it first did.
  const phase = data.phases.find((p) => p.id === key);
  if (on && phase) keepSteps(phase);
  remember();
  draw();
}

/** Everything shown that can change while the data stays the same. */
const timely = () => JSON.stringify([notes(), signedOut, isHome && data?.deliveries.map((d) => [quietFor(d), shortWhen(d.updated)])]);

/** Things to know about the page as a whole. */
function notes() {
  const list = [storedAt ? `${trouble} This page is stored on this phone, from ${when(storedAt)}.` : trouble];
  if (data && !isHome) {
    if (data.problems.length) {
      list.push(`The record is broken, so this is the last good version. What's wrong: ${data.problems.join("; ")}`);
    }
    if (data.others) list.push(`${plural(data.others, "other record")} use${data.others === 1 ? "s" : ""} this name. This is the latest.`);
    const quiet = quietFor(data);
    if (quiet) list.push(`Gone quiet: ${data.working[0]} is active, but nothing has changed for ${quiet}.`);
  }
  return list.filter(Boolean);
}

/** How long a delivery with a step of its own active has gone without a change, if that is too long. */
function quietFor(delivery) {
  const hours = (Date.now() - new Date(delivery.updated)) / 3_600_000;
  if (delivery.finished || !delivery.working.length || hours < data.quiet_hours) return null;
  if (hours < 1) return plural(Math.floor(hours * 60), "minute");
  return hours < 48 ? plural(Math.floor(hours), "hour") : plural(Math.floor(hours / 24), "day");
}

const signIn = () => h("button", { type: "button", class: "btn", "data-key": "sign in", onclick: () => location.reload() }, "Sign in again");
const showNotes = () => notes().map((note, n) => h("div", { class: "note" }, note, signedOut && n === 0 && [" ", signIn()]));

/** For the testing screens. `brief` is for where there is little room, unless the reader has to do something. */
function storedNote(brief) {
  if (!storedAt) return null;
  if (brief && !signedOut) return h("p", { class: "just mut", "data-key": "stored" }, `No signal. Stored on this phone ${when(storedAt)}.`);
  return h("div", { class: "note", "data-key": "stored" }, notes()[0], signedOut && [" ", signIn()]);
}
const themeButton = () => h("button", { type: "button", id: "theme", "data-key": "theme" }, "Light / dark");
const card = (...children) => h("section", { class: "card" }, children);

// --- Home ---

function homePage() {
  const { deliveries, unreadable } = data;
  return [
    h("div", { class: "top" }, h("h1", {}, "Deliveries"), themeButton()),
    deliveries.length > 0 && pickers(drawChoice),
    showNotes(),
    h(
      "main",
      { class: "home" },
      groups(deliveries).map(([title, rows]) => h("section", { class: "card", "data-key": `group ${title}` }, h("h2", {}, title), rows.map(homeRow))),
      unreadable.length > 0 &&
        card(h("h2", {}, "Can't be read"), unreadable.map((r) => h("div", { class: "d" }, h("b", {}, r.path), h("div", { class: "mut" }, r.problems.join("; "))))),
    ),
    !deliveries.length && !unreadable.length && h("p", {}, "There are no deliveries where this page looks. Start one with ", h("code", {}, "delivery new"), "."),
  ];
}

function homeRow(d) {
  const quiet = quietFor(d);
  const address = `${d.repo}/${d.delivery}/`;
  const extra = [quiet && `quiet for ${quiet}`, d.broken && "the record is broken"].filter(Boolean).join(", ");
  return h(
    "a",
    { class: "d", href: address, "data-key": address },
    h("b", {}, d.delivery),
    " · ",
    h("span", { class: !d.finished && d.asks && "pill needs-you" }, standing(d)),
    extra && h("span", { class: "mut" }, ` (${extra})`),
    h("span", { class: "mut about" }, groupedBy() !== "repo" && `${d.repo} · `, `updated ${shortWhen(d.updated)}`),
    bar(d.counts),
  );
}

function standing(d) {
  if (d.finished) return `finished ${shortWhen(d.finished)}`;
  if (d.asks) return `${plural(d.asks, "thing")} for you`;
  if (d.now.length > 1) return `${d.now.length} steps under way`;
  if (d.now.length) return d.now[0].title;
  if (d.counts.blocked) return `${plural(d.counts.blocked, "step")} blocked`;
  return d.next.length ? `next: ${d.next[0]}` : "nothing under way";
}

function bar(counts) {
  const parts = ["done", "active", "needs-you", "blocked", "todo"].map((status) => {
    const part = h("i", { class: `b-${status}` });
    part.style.flexGrow = (counts[status] ?? 0) + (status === "todo" ? (counts.parked ?? 0) : 0);
    return part;
  });
  return h("span", { class: "bar", "aria-hidden": "true" }, parts);
}

// --- A delivery ---

function deliveryPage() {
  const d = data;
  document.title = `${d.title} · ${d.repo}`;
  const tab = location.hash.slice(1) in TABS ? location.hash.slice(1) : "overview";
  const state = d.finished ? `Finished ${when(d.finished)}` : `Updated ${when(d.updated)}`;
  const views = { overview, phases: phasesView, documents, notes: notesView };
  return [
    h("div", { class: "top" }, h("a", { href: "../../", "data-key": "home" }, "‹ All deliveries"), themeButton()),
    h("div", { class: "repo" }, h("b", {}, d.repo), ` / ${d.delivery}`),
    h("h1", {}, d.title),
    h("div", { class: "mut" }, state),
    d.finished && h("div", { class: "mut" }, kept(d)),
    showNotes(),
    h(
      "nav",
      { "aria-label": "Views" },
      Object.entries(TABS).map(([id, name]) => h("a", { href: `#${id}`, "aria-current": id === tab && "page", "data-key": `tab ${id}` }, name)),
    ),
    h("main", {}, views[tab](d)),
  ];
}

/** Whether a finished delivery's folder can go. */
function kept({ archived, kept }) {
  const lacking = plural(kept.left_out, "other file");
  if (archived) {
    const lacks = kept.trouble ? ` Not all of it was copied: ${kept.trouble}.` : kept.left_out ? ` It lacks ${lacking}, too many or too large to keep.` : "";
    return `Its folder has gone. This is the copy that was kept.${lacks}`;
  }
  if (kept.trouble) return `Leave its folder where it is: ${kept.trouble}.`;
  if (!kept.current) return `Leave its folder where it is for now: ${kept.at ? "the last changes haven't been copied yet" : "no copy has been made yet"}.`;
  if (kept.left_out) return `Its documents are kept, but not ${lacking}, too many or too large. Those go when its folder does.`;
  return "Kept. This page and its documents stay when its folder goes.";
}

function overview(d) {
  const asks = d.asks.filter((a) => a.state === "open");
  const drawn = diagram(d, reader.opened, columns(), { open, show: showStep });
  redrawLines = drawn.lines;
  sizes.disconnect();
  sizes.observe(drawn.element);
  const colours = { type: "button", "data-key": "colours", "aria-expanded": String(reader.key), onclick: () => change({ key: !reader.key }) };
  return h(
    "div",
    { class: "grid" },
    h("div", { class: "needs-c" }, notTaken(), asks.length ? needsYou(d, asks) : [waitingNote(), card(h("b", {}, "Nothing needs you."))], resultsCard(d)),
    h(
      "section",
      { class: "card dia-c" },
      h("div", { class: "dh" }, h("h2", {}, "Progress"), h("button", colours, "Colours")),
      reader.key && h("div", { class: "key" }, Object.keys(STATUS).map(pill)),
      d.phases.length ? drawn.element : h("p", { class: "mut" }, "Nothing is planned yet."),
    ),
    h("div", { class: "since-c" }, updates(d), nowAndNext(d, asks)),
  );
}

function needsYou(d, asks) {
  const answering = may(d);
  const line = (a) => (a.guided && answering ? session.lineOf(d, a) : { text: askMore(a), open: () => showStep(a.step) });
  return h(
    "section",
    { class: "card need" },
    h("h2", {}, `Needs you (${asks.length})`),
    answering && asks.some((a) => a.guided) && session.startButton(d),
    answering && asks.some((a) => a.guided) && h("p", { class: "mut", "data-key": "saved" }, session.saved(d)),
    waitingNote(),
    asks.map((a, n) => {
      const { text: more, open } = line(a);
      return h(
        "button",
        { type: "button", class: "ask", "data-key": `ask ${a.id}`, onclick: open },
        h("span", { class: "n" }, n + 1),
        h("span", {}, h("b", {}, a.text), more && h("span", { class: "mut rec" }, more)),
        h("i", { "aria-hidden": "true" }, "›"),
      );
    }),
  );
}

function askMore({ recommend, guided }) {
  if (guided) return `${plural(guided.questions.length, "question")}${guided.revision ? ` on ${guided.revision}` : ""}, ${guided.answered} of ${guided.asked} answered`;
  return recommend && `Recommended: ${recommend}`;
}

function updates(d) {
  if (!d.updates.length) return card(h("h2", {}, "Since you last looked"), h("p", { class: "mut" }, "No updates yet."));
  // Updates are stamped to the minute, so one from the minute of the last look may have come after it.
  const minute = (at) => Math.floor(new Date(at) / 60_000);
  const fresh = d.looked ? d.updates.filter((u) => minute(u.at) >= minute(d.looked)).length : d.updates.length;
  const few = Math.min(fresh, SHOWN_UPDATES);
  const shown = reader.updates ? d.updates : d.updates.slice(0, few);
  const more = d.updates.length - few;
  return card(
    h("h2", {}, "Since you last looked"),
    !fresh && h("p", { class: "mut" }, `Nothing new since ${when(d.looked)}.`),
    shown.map((u, n) => row(shortWhen(u.at), h("span", { "data-key": `update ${u.at} ${u.text}`, class: reader.updates && n < fresh && d.looked && "fresh" }, u.text))),
    more > 0 &&
      h("button", { type: "button", class: "btn", "data-key": "updates", onclick: () => change({ updates: !reader.updates }) }, reader.updates ? "Show fewer" : `${more} earlier`),
  );
}

const row = (label, content) => h("div", { class: "up" }, h("span", { class: "label" }, label), content);

function nowAndNext(d, asks) {
  const line = (label) => (id) => {
    const step = d.steps.find((s) => s.id === id);
    return row(label, h("button", { type: "button", "data-key": `${label} ${id}`, onclick: () => showStep(id) }, step.title));
  };
  const idle = d.finished
    ? "This delivery is finished."
    : asks.length
      ? "No agent is working. It's waiting for you."
      : "No agent is working.";
  return card(h("h2", {}, "Now and next"), d.now.length ? d.now.map(line("Now")) : row("Now", h("span", {}, idle)), d.next.map(line("Next")));
}

function phasesView(d) {
  if (!d.phases.length) return card(h("p", { class: "mut" }, "Nothing is planned yet."));
  return card(
    d.phases.map((p) => {
      const steps = stepsIn(d, p);
      const isOpen = reader.listed[p.id] ?? startsOpen(p, steps);
      const toggle = () => change({ listed: { ...reader.listed, [p.id]: !isOpen } });
      return h(
        "div",
        { class: "pr" },
        h("button", { type: "button", class: "head", "aria-expanded": String(isOpen), "data-key": `phase ${p.id}`, onclick: toggle }, h("span", {}, p.title), pill(p.status)),
        isOpen && [testPlans(d, steps), steps.map(phaseStep), !steps.length && h("p", { class: "mut" }, "No steps yet."), h("div", { class: "end" })],
      );
    }),
  );
}

/** The phase's own test plans, and any that its asks point to. */
function testPlans(d, steps) {
  const ids = steps.map((s) => s.id);
  const asked = d.asks.filter((a) => ids.includes(a.step)).map((a) => a.doc);
  const plans = d.docs.filter((doc) => doc.kind === "test plan" && (ids.includes(doc.step) || asked.includes(doc.id)));
  return h(
    "div",
    { class: "slot" },
    h("b", {}, "Test plan"),
    plans.map((doc) => h("div", {}, h("a", { class: "btn", href: `docs/${doc.id}`, "data-key": `plan ${doc.id}` }, doc.title))),
    !plans.length && h("div", { class: "mut" }, "None yet"),
  );
}

function phaseStep(s) {
  const notes = [s.status === "blocked" && `Blocked: ${s.blocked_by}`, s.failure && `Check found: ${s.failure}`, s.outcome];
  return h(
    "button",
    { type: "button", class: "st", "data-key": `step ${s.id}`, onclick: () => showStep(s.id) },
    h("span", {}, s.title),
    pill(s.status),
    notes.filter(Boolean).map((note) => h("span", { class: "mut" }, note)),
  );
}

const OTHERS_EVERY = 30_000;
let others = null; // The files nobody published. They are not in the record, so they are asked for apart from it.
let othersAt = 0;

async function askForOthers() {
  if (Date.now() - othersAt < OTHERS_EVERY) return;
  othersAt = Date.now();
  try {
    const answer = await fetch("files.json", { cache: "no-cache" });
    if (!answer.ok) return;
    const latest = await answer.json();
    if (JSON.stringify(latest) === JSON.stringify(others)) return;
    others = latest;
    draw();
  } catch {} // The page already says when it can't reach the server.
}

function otherFiles() {
  askForOthers();
  if (!others?.files.length && !others?.folders.length) return null;
  const address = (path) => `files/${path.split("/").map(encodeURIComponent).join("/")}`;
  const line = (path, more) => h("a", { class: "doc", href: address(path), "data-key": `file ${path}` }, h("span", { class: "t" }, path), h("span", { class: "mut" }, more));
  return card(
    h("h2", {}, "Other files"),
    h("p", { class: "mut" }, "In the delivery's folder, but not published as documents."),
    others.folders.map(([name, count]) => line(`${name}/`, plural(count, "file"))),
    others.files.map((name) => line(name, null)),
  );
}

const documents = (d) => [published(d), otherFiles()];

function published(d) {
  if (!d.docs.length) return card(h("p", { class: "mut" }, "No documents yet."));
  const kinds = ["All", ...new Set(d.docs.map((doc) => doc.kind))];
  const kind = kinds.includes(reader.kind) ? reader.kind : "All";
  const phaseOf = (doc) => d.steps.find((s) => s.id === doc.step).phase;
  const phases = d.phases.filter((p) => d.docs.some((doc) => phaseOf(doc) === p.id));
  const phase = phases.some((p) => p.id === reader.phase) ? reader.phase : "";
  const shown = d.docs.filter((doc) => (kind === "All" || doc.kind === kind) && (!phase || phaseOf(doc) === phase));
  const chip = (name) =>
    h("button", { type: "button", "aria-pressed": String(name === kind), "data-key": `kind ${name}`, onclick: () => change({ kind: name }) }, name[0].toUpperCase() + name.slice(1));
  const option = (id, name) => h("option", { value: id, selected: id === phase }, name);
  const pickPhase = { "aria-label": "Phase", "data-key": "phase filter", onchange: (event) => change({ phase: event.target.value }) };
  return [
    h("div", { class: "chips" }, kinds.map(chip), phases.length > 1 && h("select", pickPhase, option("", "All phases"), phases.map((p) => option(p.id, p.title)))),
    card(shown.map((doc) => docRow(d, doc)), !shown.length && h("p", { class: "mut" }, "None of that type in that phase.")),
  ];
}

function notesView(d) {
  const list = d.docs.filter((doc) => doc.kind === "note");
  return card(h("h2", {}, "Notes"), list.map((doc) => docRow(d, doc)), !list.length && h("p", { class: "mut" }, "No notes yet."));
}

// --- The sheet for one step ---

function showStep(id) {
  reader.sheet = id;
  reader.from = document.activeElement?.closest("[data-key]")?.dataset.key;
  fillSheet();
  if (!dialog.open) dialog.showModal();
  sheet.scrollTop = 0;
}

function fillSheet() {
  if (!reader.sheet) return;
  const step = data.steps.find((s) => s.id === reader.sheet);
  if (!step) return dialog.close();
  const place = sheet.scrollTop;
  const focused = sheet.contains(document.activeElement) && document.activeElement !== sheet;
  const key = document.activeElement?.dataset.key;
  const close = h("button", { type: "button", class: "btn", onclick: () => dialog.close() }, "Close");
  const asks = may(data) ? data.asks.filter((a) => a.step === step.id && a.guided && a.state !== "withdrawn") : [];
  const answer = asks.map((a) => session.sheetButton(data, a, () => dialog.close()));
  sheet.replaceChildren(...[stepSheet(data, step), answer, close].flat(Infinity).filter(Boolean));
  sheet.scrollTop = place;
  const same = key && sheet.querySelector(`[data-key="${CSS.escape(key)}"]`);
  if (focused) (same || close).focus({ preventScroll: true });
}

dialog.addEventListener("click", (event) => event.target === dialog && dialog.close());
dialog.addEventListener("close", () => {
  reader.sheet = null;
  app.querySelector(`[data-key="${CSS.escape(reader.from ?? "")}"]`)?.focus({ preventScroll: true });
});

// --- Size ---

const columns = () => (innerWidth >= 1030 ? 3 : 2); // Boxes abreast. Below that, the side column leaves too little room.
let drawnFor = columns();
const sizes = new ResizeObserver(() => {
  if (drawnFor !== columns()) {
    drawnFor = columns();
    draw();
  } else {
    redrawLines();
  }
});

let wasTesting = !isHome && session.isOpen();
addEventListener("hashchange", () => {
  if (!data || isHome) return;
  const testing = session.moved();
  const back = wasTesting && !testing;
  wasTesting = testing;
  if (testing) return;
  draw();
  if (back) return scrollTo(0, 0);
  const nav = document.querySelector("nav");
  if (nav.getBoundingClientRect().top <= 0) scrollTo(0, nav.parentElement.querySelector("main").offsetTop - nav.offsetHeight);
});

if (!isHome) {
  session.setUp(app, { data: () => data, storedNote, load, draw, say: (words) => (said.textContent = words) });
  setUp((entries, replies) => {
    tell(entries, replies);
    draw();
    if (replies) load();
  });
  addEventListener("online", keepAsking);
}
keepAsking();
