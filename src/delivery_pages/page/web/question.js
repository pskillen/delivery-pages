// One question on its own screen, and what a tap or typing there does.

import { button, go, heading, LIST, live, may, page, route, toAsk } from "./common.js";
import { h } from "./dom.js";
import { send, sendSoon } from "./sending.js";
import { sent, waitingNote } from "./status.js";
import { clean, given, isOdd, mentioned, noteLeft, range, said, typed } from "./testing.js";
import * as phone from "./unsent.js";

const PAUSE = 260; // Long enough to see which button was taken.
export const NOTE = 500; // Characters, as the server allows.
const HOLD = 1000; // For the request at an OK to be seen before anything can answer it.
const ELSE = "Something else";

let current = null; // The question on show, by its place.
let noteOpen = false;
let wrong = null; // What is wrong with what was typed.
let last = null; // The question just answered, by its place.
let moving; // The timer that goes on to the next question.
let request = null; // The seal of the OK on show. Other words are another request.
let holding = null; // The timer until Yes and No work at an OK.
let gap = 0; // Pixels over Yes and No, so that they aren't where an answer to the question before was.
const spots = new Map(); // Where the answers to the question on show have been.
let early = false; // Whether a finger went down before that.

addEventListener("pointerdown", () => (early = holding != null), true);

// --- Keeping answers ---

const about = ({ ask, q }, row, words) => ({ ask: ask.text, q: row?.name ? `${q.text} ${row.name}:` : q.text, said: words });
const answersTo = (item) => item.rows.map((row) => given(item.ask, item.q, row, item.on));
const draftOf = (item) => phone.kept().drafts[item.place] ?? {};
const noteOf = (item) => draftOf(item).note ?? answersTo(item).find((x) => x?.note)?.note ?? "";

/** Keeps an answer on this phone. A note stays with it when the answer changes. */
export function put(item, row, what, note = given(item.ask, item.q, row, item.on)?.note) {
  const { ask, q, on } = item;
  const answer = { ask: ask.id, q: q.id, row: row.name ?? undefined, revision: on ?? undefined, seal: q.seal, ...what, note: note || undefined };
  phone.put(answer, about(item, row, said(q, what) + (note ? `. ${note}` : "")));
}

/**
 * Puts the note that is being written with the answers it is about: the odd ones, or else all. Never at an OK: that would
 * give it again, and later than a No from chat. There the note goes with a tap on Yes or No.
 */
export function spread(item) {
  if (item.q.kind === "ok") return;
  const { note, was } = draftOf(item);
  if (note == null) return;
  const answers = answersTo(item);
  const text = clean(note);
  item.rows.forEach((row, n) => {
    const x = answers[n];
    if (!x || (x.note && x.note !== was)) return; // No answer yet, or a note of its own.
    const mine = !answers.some(isOdd) || isOdd(x) ? text : "";
    if ((x.note ?? "") !== mine) put(item, row, x.missed ? { missed: x.missed } : { value: x.value }, mine);
  });
  phone.draft(item.place, { was: text }, about(item));
}

function writeNote(item, text) {
  const { note, was } = draftOf(item);
  phone.draft(item.place, { note: text, was: note == null ? noteOf(item) : was }, about(item));
  spread(item);
  sendSoon();
  page.refresh();
}

const plainly = (x) => (!x || x.missed ? "" : String(x.value));

/** What was typed, if it isn't the answer already. */
export function unsaved(item) {
  const { typed: text } = draftOf(item);
  return text?.trim() && text.trim() !== plainly(answersTo(item)[0]) ? text : null;
}

/** Saves what was typed. Says whether nothing is left that isn't saved. */
function save(item) {
  const text = unsaved(item);
  if (text != null) {
    const { value, wrong: problem } = typed(item.q, text);
    wrong = problem ?? null;
    if (wrong) return false;
    put(item, item.rows[0], { value });
  }
  wrong = null;
  phone.draft(item.place, { typed: undefined }, about(item));
  return true;
}

/** However the person leaves a question, what they typed is saved if it can be, and otherwise stays in its box. */
export function leave() {
  clearTimeout(moving);
  const item = current && page.data() && may(page.data()) && live().find((i) => i.place === current);
  if (item) {
    save(item);
    spread(item);
    const answers = answersTo(item);
    if (answers.some(Boolean) && noteLeft({ ...item, answers }) == null) phone.draft(item.place, { note: undefined, was: undefined }, about(item));
  }
  current = wrong = null;
  noteOpen = false;
  letGo();
}

/** Yes and No at an OK do nothing yet: the tap may be meant for the question before. */
function hold(seal) {
  letGo();
  request = seal;
  holding = setTimeout(() => {
    holding = null;
    page.refresh();
    page.say("Yes and No work now.");
  }, HOLD);
}

/** Something above has moved the buttons, so a tap may be meant for what was there. */
export function holdAgain() {
  if (request == null) return;
  const was = gap;
  hold(request);
  gap = was;
  page.refresh();
}

function letGo() {
  clearTimeout(holding);
  holding = request = null;
  gap = 0;
}

/** Notes where the answers to the question on show are. They move when "All yes" goes or a note comes. */
export function noteSpots() {
  for (const e of document.querySelectorAll(".asking .big")) {
    const spot = e.getBoundingClientRect();
    spots.set(`${spot.left} ${spot.top}`, spot);
  }
}

/** Moves Yes and No at an OK down, if Yes would be where an answer to the question before was. */
export function keepClear() {
  const were = [...spots.values()];
  spots.clear();
  const yes = holding != null && document.querySelector(".asking [data-key='0 yes']").getBoundingClientRect();
  const isOver = (old) => yes.left < old.right && yes.right > old.left && yes.top < old.bottom && yes.bottom > old.top;
  if (!yes || !were.some(isOver)) return;
  gap = Math.ceil(Math.max(...were.map((old) => old.bottom)) - yes.top) + 10;
  page.refresh();
}

// --- Going on ---

/** After an answer: on to the next question, unless there is something to say about this one. */
function settle(item, moveOn = true) {
  clearTimeout(moving);
  spread(item);
  send();
  const answers = answersTo(item);
  if (moveOn && answers.every(Boolean) && !answers.some(isOdd) && !noteOpen && !noteOf(item)) moving = setTimeout(() => onward(item), PAUSE);
  page.refresh();
}

function onward({ place }) {
  const list = live(route()[1]);
  last = place;
  const next = list[list.findIndex((i) => i.place === place) + 1];
  go(next ? toAsk(next) : LIST);
}

function next(item) {
  const typing = unsaved(item) != null;
  if (!save(item)) {
    page.refresh();
    document.querySelector(".typed input").focus();
  } else if (typing && isOdd(answersTo(item)[0])) {
    settle(item, false); // First it asks what happened.
  } else {
    onward(item);
  }
}

function without(item, missed) {
  phone.draft(item.place, { typed: undefined }, about(item));
  const answers = answersTo(item);
  item.rows.forEach((row, n) => (!answers[n] || item.rows.length === 1) && put(item, row, { missed }));
  if (missed === "unsure") return settle(item, false);
  spread(item);
  send();
  onward(item);
}

// --- Drawing ---

/** `isNew` says that another screen was on show until now. */
export function question(list, n, aside, isNew) {
  const item = list[n];
  const { ask, q, on, rows, answers } = item;
  current = item.place;
  const isOk = q.kind === "ok";
  if (isOk && (isNew || request !== q.seal)) hold(q.seal);
  const all = answers.every(Boolean);
  const odd = answers.some(isOdd);
  const note = noteOf(item);
  const noteWaits = noteLeft(item) != null;
  const showNote = noteOpen || odd || !!note || noteWaits;
  const undo = n > 0 && list[n - 1].place === last && list[n - 1].done && list[n - 1];
  const refused = rows.map((row) => phone.refusedAt(phone.placeOf({ ask: ask.id, q: q.id, row: row.name, revision: on }))).filter(Boolean);
  const newer = phone.kept().on[ask.guided.revision]?.moved && ask.guided.revision;
  const toggleNote = () => {
    noteOpen = !noteOpen;
    page.refresh();
    document.querySelector("#session textarea")?.focus();
  };
  const asks = answers.some((x) => x?.standing === "not-expected") ? "Not what was expected. What happened?" : odd ? "What made it hard to say?" : "Note";
  const about = on ? ["Testing ", h("b", {}, on), " ", h("a", { href: `#test/on/${encodeURIComponent(ask.guided.revision)}` }, "Change")] : "Not about a revision";

  return [
    h(
      "div",
      { class: "side", "data-key": "side" },
      h("div", { class: "top" }, h("a", { href: "#overview" }, "‹ Overview"), h("a", { href: `#${LIST}` }, "All questions")),
      h("div", { class: "where" }, h("span", {}, about), sent(list)),
      far(n + 1, list.length),
      waitingNote(true),
      newer && h("div", { class: "note", "data-key": "newer" }, `${newer} is ready to test. These answers are still about ${on}. `, h("a", { href: "#test" }, `Test ${newer}`)),
      undo && h("p", { class: "just mut", "data-key": "undo" }, `Your last answer: ${[...new Set(undo.answers.map((x) => x.said))].join(", ")}. `, h("a", { href: `#${toAsk(undo)}` }, "Change")),
      h("div", { class: "aside", "data-key": "aside" }, aside),
    ),
    h(
      "main",
      { class: "q", "data-key": "question" },
      h("div", { class: "mut" }, `${ask.text} · ${n + 1} of ${list.length}`),
      ask.guided.setup && h("p", { class: "setup" }, ask.guided.setup),
      heading(isOk && h("small", {}, "OK to go ahead? "), q.text),
      isOk && [ask.why && h("p", {}, ask.why), h("p", { class: "mut" }, "Yes allows exactly this and nothing else."), ways(item)],
      hint(q),
      before(item),
      refused.map((e) => h("p", { class: "held" }, `Your answer “${e.about.said}” wasn't taken: ${e.why}.`)),
    ),
    h(
      "div",
      { class: `ways ${isOk ? "after" : ""}`, "data-key": "ways" },
      !isOk && ways(item),
      showNote &&
        h(
          "label",
          { class: "why", "data-key": "note" },
          h("span", {}, asks),
          h("textarea", { rows: "2", maxlength: NOTE, placeholder: "Optional. A few words help the agent.", oninput: (event) => writeNote(item, event.target.value) }, note),
          noteWaits && h("span", { class: "held", "data-key": "not sent" }, `Not sent yet. ${goesWith(isOk, all)}`),
        ),
      h(
        "div",
        { class: "less", "data-key": "less" },
        !isOk && button({ disabled: rows.length > 1 && all, onclick: () => without(item, "unsure") }, "Not sure"),
        !isOk && button({ disabled: rows.length > 1 && all, onclick: () => without(item, "skipped") }, "Skip"),
        button({ "aria-expanded": String(showNote), onclick: toggleNote }, "Note"),
      ),
      h(
        "div",
        { class: "nav2", "data-key": "nav" },
        button({ class: "btn", disabled: n === 0, onclick: () => go(toAsk(list[n - 1])) }, "‹ Back"),
        button({ class: `btn ${all ? "strong" : ""}`, onclick: () => next(item) }, isOk && !all ? "Not now ›" : "Next ›"),
      ),
    ),
  ];
}

function goesWith(isOk, isAnswered) {
  if (!isOk) return "The note goes with your answer. Not sure and Skip count too.";
  return isAnswered ? "To send it, tap Yes or No again." : "The note goes with your Yes or No.";
}

function far(n, of) {
  const line = h("i");
  line.style.width = `${(100 * n) / of}%`; // The page's policy allows no style in the markup.
  return h("div", { class: "far", role: "img", "aria-label": `Question ${n} of ${of}` }, line);
}

function hint(q) {
  if (q.kind !== "number") return null;
  const text = q.suggest ? `Suggested: ${q.suggest}` : q.expect && `Expected: ${q.expect}${q.unit ? ` ${q.unit}` : ""}`;
  return text && h("p", { class: "mut" }, text);
}

/** What was answered on the latest other revision. */
function before({ q, on, rows }) {
  const revision = rows.flatMap((row) => row.others.filter((a) => a.revision !== on))[0]?.revision;
  const old = rows.map((row) => [row.name, row.others.find((a) => a.revision === revision)]).filter(([, a]) => a);
  if (!old.length) return null;
  const words = old.map(([name, a]) => `${name ? `${name} ` : ""}${mentioned(q, a)}${a.note ? `, “${a.note}”` : ""}`);
  return h("p", { class: "mut" }, `On ${revision}: ${words.join("; ")}`);
}

/** The buttons or the box to answer with. */
function ways(item) {
  const { q, rows, answers } = item;
  const isOk = q.kind === "ok";
  const answer = (row, value) => {
    if (isOk && (holding != null || early)) return void (early = false);
    noteOpen ||= q.kind === "pick" && value === ELSE;
    if (isOk) {
      put(item, row, { value }, clean(noteOf(item)));
      phone.draft(item.place, { note: undefined, was: undefined }, about(item));
    } else {
      put(item, row, { value });
    }
    settle(item);
  };
  const choice = (n, value, label) =>
    button({ class: "big", disabled: isOk && holding != null, "data-key": `${n} ${value}`, "aria-pressed": String(answers[n]?.value === value), "aria-label": rows[n].name && `${rows[n].name}: ${label}`, onclick: () => answer(rows[n], value) }, label);

  if (isOk) {
    const pair = h("div", { class: "pair", "data-key": "ok" }, choice(0, "yes", "Yes, go ahead"), choice(0, "no", "No"));
    if (gap) pair.style.paddingTop = `${gap}px`;
    return pair;
  }
  if (q.kind === "pick") return h("div", { class: "stack" }, [...q.pick, ELSE].map((one) => choice(0, one, one)));
  if (q.kind !== "yes-no") return box(item);
  if (!rows[0].name) return h("div", { class: "pair" }, choice(0, "yes", "Yes"), choice(0, "no", "No"));
  const every = () => {
    rows.forEach((row) => put(item, row, { value: q.expect }));
    settle(item);
  };
  return [
    rows.map((row, n) => h("div", { class: "of", "data-key": `row ${row.name}` }, h("span", {}, row.name), choice(n, "yes", "Yes"), choice(n, "no", "No"))),
    rows.length > 1 && !answers.some(Boolean) && button({ class: "big main", "data-key": "every", onclick: every }, `All ${q.expect}`),
  ];
}

/** Some phones' number keypads have no minus. */
const needsMinus = (q) => q.kind === "number" && (q.min != null ? q.min < 0 : q.expect == null || range(q.expect)[0] < 0);

function box(item) {
  const { q, answers } = item;
  const write = (text) => {
    wrong = null;
    phone.draft(item.place, { typed: text }, about(item));
    page.refresh();
  };
  const turn = (event) => {
    const input = event.currentTarget.form.elements.answer;
    input.value = /^[-−]/.test(input.value) ? input.value.slice(1) : `-${input.value.replace(/^\+/, "")}`;
    input.focus();
    write(input.value);
  };
  const submit = (event) => {
    event.preventDefault();
    const input = event.target.elements.answer;
    if (!input.value.trim()) wrong = typed(q, "").wrong;
    else if (save(item)) return settle(item);
    page.refresh();
    input.focus();
  };
  const typing = {
    name: "answer",
    inputmode: q.kind === "number" && "decimal",
    maxlength: q.kind === "number" ? 20 : 200,
    "aria-label": q.text,
    "aria-invalid": wrong && "true",
    autocomplete: "off",
    value: draftOf(item).typed ?? plainly(answers[0]),
    oninput: (event) => write(event.target.value),
  };
  return [
    h(
      "form",
      { class: "typed", "data-key": "box", onsubmit: submit },
      needsMinus(q) && button({ class: "big sign", "aria-label": "Plus or minus", onclick: turn }, "±"),
      h("input", typing),
      q.unit && h("span", {}, q.unit),
      h("button", { class: "big main" }, "Save"),
    ),
    wrong && h("p", { class: "held", role: "alert", "data-key": "wrong" }, wrong),
  ];
}
