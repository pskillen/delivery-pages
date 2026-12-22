// Works out what there is to test and how it stands, from the data and what this phone holds. It draws nothing.

import { held, kept, placeOf } from "./unsent.js";

/** As the server keeps a text: without line breaks or double spaces. */
export const clean = (text) => text.trim().replace(/\s+/g, " ");
export const same = (a, b) => (a ?? "").toLowerCase() === (b ?? "").toLowerCase();

// --- One answer ---

/** How an answer stands that the server hasn't judged yet. docs/answering.md has the rules. */
export function judged(q, { value, missed }) {
  if (missed) return missed;
  if (q.kind === "ok") return value === "yes" ? "ok-waiting" : "ok-refused"; // Only the server can call it an OK.
  if (q.expect == null) return "given";
  if (q.kind !== "number") return same(String(value).trim(), q.expect.trim()) ? "expected" : "not-expected";
  const [least, most] = range(q.expect);
  return value >= least && value <= most ? "expected" : "not-expected";
}

/** "5", "1 or more", "5 or less" or "1 to 5". */
export function range(text) {
  const [, first, way, last] = text.match(/^(\S+)(?: (or more|or less)| to (\S+))?$/);
  if (way === "or more") return [Number(first), Infinity];
  if (way === "or less") return [-Infinity, Number(first)];
  return [Number(first), Number(last ?? first)];
}

export function said(q, { value, missed }) {
  if (missed) return { skipped: "Skipped", unsure: "Not sure" }[missed];
  if (q.kind === "ok") return value === "yes" ? "Yes, go ahead" : "No";
  if (q.kind === "yes-no") return value === "yes" ? "Yes" : "No";
  if (q.kind !== "number") return value;
  return `${q.min < 0 && value > 0 ? "+" : ""}${value}${q.unit ? ` ${q.unit}` : ""}`;
}

/** The same inside a sentence. */
export const mentioned = (q, x) => (q.kind === "yes-no" || x.missed ? x.said.toLowerCase() : x.said);

/** What is wrong with what was typed, or the value it stands for. */
export function typed(q, text) {
  const words = clean(text);
  if (q.kind === "text") return words ? { value: words } : { wrong: "Type an answer first." };
  const plain = words.replace("−", "-");
  if (!/^[+-]?(\d+(\.\d*)?|\.\d+)$/.test(plain)) return { wrong: "Type a number, such as 12 or 3.5." };
  const value = Number(plain);
  if ((q.min != null && value < q.min) || (q.max != null && value > q.max)) {
    if (q.max == null) return { wrong: `It has to be ${q.min} or more.` };
    if (q.min == null) return { wrong: `It has to be ${q.max} or less.` };
    return { wrong: `It has to be from ${q.min} to ${q.max}.` };
  }
  return { value };
}

/** The answer on this revision: the one on this phone if there is one, or else the server's. */
export function given(ask, q, row, on) {
  const mine = held(placeOf({ ask: ask.id, q: q.id, row: row.name, revision: on }));
  if (mine) {
    const { value, missed, note } = mine.answer;
    return { value, missed, note, at: mine.answer.at, revision: on, said: said(q, mine.answer), standing: judged(q, mine.answer), waiting: !mine.reply };
  }
  if (on === ask.guided.revision) return row.answer;
  return row.others.find((a) => same(a.revision, on)) ?? null;
}

export const isOdd = (x) => ["not-expected", "unsure"].includes(x?.standing);

/** The note at a question that the server won't get until there is a tap on an answer, if any. "" is one taken back. */
export function noteLeft({ q, place, answers }) {
  const { note } = kept().drafts[place] ?? {};
  if (note == null) return null;
  const text = clean(note);
  const isLeft = q.kind === "ok" ? text !== (answers[0]?.note ?? "") : text && !answers.some(Boolean);
  return isLeft ? text : null;
}

// --- What is asked ---

const byPhone = (rev) => (rev == null ? null : kept().on[rev]);

/** Whether the person has said what they have, since the ask is about this revision. */
export const isConfirmed = (rev) => rev == null || (byPhone(rev) != null && !byPhone(rev).moved);

/** In a session, what the person said they have. Elsewhere only if they said so about this very revision. */
export const onOf = (rev, inSession) => ((inSession || isConfirmed(rev)) && byPhone(rev)?.on) || rev;

/** The asks to go through together: the open ones, and those answered on the same revision or not read by an agent yet. */
export function round(d, also) {
  const all = d.asks.filter((a) => a.guided && a.state !== "withdrawn");
  const open = all.filter((a) => a.state === "open");
  const about = new Set(open.map((a) => a.guided.revision).filter(Boolean));
  const latest = !about.size && d.revisions.findLast((r) => all.some((a) => a.guided.revision === r.id))?.id;
  const isLate = ({ guided: { revision, unread } }) => (revision ? revision === latest && (unread || !open.length) : unread);
  return all.filter((a) => open.includes(a) || about.has(a.guided.revision) || isLate(a) || a.id === also);
}

/** Each question to go through, with the rows that are asked and their answers. */
export function items(d, { inSession = false, also } = {}) {
  return round(d, also).flatMap((ask) => {
    const on = onOf(ask.guided.revision, inSession);
    return ask.guided.questions
      .filter((q) => q.kind !== "ok" || on === ask.guided.revision)
      .map((q) => {
        const rows = q.rows.filter((row) => row.asked);
        const answers = rows.map((row) => given(ask, q, row, on));
        return { ask, q, on, rows, answers, done: answers.every(Boolean), place: JSON.stringify([ask.id, q.id, on]) };
      })
      .filter((item) => item.rows.length);
  });
}

export const revision = (d, id) => d.revisions.find((r) => same(r.id, id));

/** "2.1 on The shed" */
export function named(d, id) {
  const where = revision(d, id)?.on;
  return where ? `${id} on ${where}` : id;
}

// --- All the answers on one revision. An OK is no result, so it isn't here ---

export function results(d, rev) {
  return d.asks
    .filter((a) => a.guided?.revision)
    .flatMap((ask) => ask.guided.questions.filter((q) => q.kind !== "ok").flatMap((q) => q.rows.map((row) => ({ ask, q, row, answer: given(ask, q, row, rev) }))));
}

export const wasTested = (d, rev) => results(d, rev).some((r) => r.answer) || noticedOn(d, rev).length > 0;

export function noticedOn(d, rev) {
  const mine = kept().waiting.filter((e) => !e.answer.q && (e.answer.revision ?? null) === rev).map((e) => e.answer);
  const theirs = d.noticed.filter((n) => n.revision === rev && (n.from_chat || !mine.some((m) => m.ask === n.ask)));
  return [...theirs, ...mine];
}

const isLeft = (ask, row, rev) => ask.guided.revision === rev && ask.state === "open" && row.asked;
export const wasFine = (ask, row, rev) => ask.guided.revision === rev && row.fine_before;

export function counted(d, rev) {
  const n = {};
  let fine = 0;
  for (const { ask, row, answer } of results(d, rev)) {
    const how = answer?.standing ?? (isLeft(ask, row, rev) ? "left" : null);
    if (how) n[how] = (n[how] ?? 0) + 1;
    else if (wasFine(ask, row, rev)) fine += 1;
  }
  const words = [
    n.expected && `${n.expected} as expected`,
    n["not-expected"] && `${n["not-expected"]} not${n.expected ? "" : " as expected"}`,
    n.given && `${n.given} noted`,
    n.unsure && `${n.unsure} not sure`,
    n.skipped && `${n.skipped} skipped`,
    n.left && `${n.left} not answered yet`,
  ];
  const text = words.filter(Boolean).join(", ") || "Nothing answered yet";
  return { text: text[0].toUpperCase() + text.slice(1), fine };
}

// --- For the agent ---

/** What the person pastes into the agent's chat. Every OK is in it in full, and only the server says what is one. */
export function message(d, list) {
  const done = list.filter((i) => i.done).length;
  const all = done === list.length;
  const revisions = [...new Set(list.map((i) => i.on).filter(Boolean))].map((rev) => named(d, rev)).join(" and ");
  const other = list.find((i) => i.on !== i.ask.guided.revision);
  const what = other ? `${revisions}, not ${other.ask.guided.revision}` : revisions;
  const count = `${done} of ${list.length}`;
  const tested = all ? `I've finished testing ${what}.` : `I've done part of the testing of ${what}: ${count} answered.`;
  const start = what ? tested : all ? "I've answered your questions." : `I've answered ${count} of your questions.`;
  const oks = list.filter((i) => i.answers[0]?.standing === "ok").map(({ q, answers: [{ note }] }) => `Yes, go ahead: ${q.text.replace(/\?$/, ".")}${note ? ` My note: ${note}` : ""}`);
  return [[start, ...oks, "Read the results, then carry on:"].join(oks.length ? "\n" : " "), d.answering.file.path].join("\n");
}
