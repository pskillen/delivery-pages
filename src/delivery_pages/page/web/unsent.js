// What this phone holds for one delivery: answers the server hasn't got yet or didn't take, and what was typed but not
// saved. Nothing else writes to this storage. It is read afresh each time, so that two tabs don't undo each other.

const KEY = `delivery-pages.testing ${location.pathname}`;

let text; // As last read, with what it says.
let known = blank();
let safe = true; // Whether it is really kept, and not only until this page closes.

/**
 * waiting: answers to send, and those sent but not yet in the data. refused: those that didn't count, and why.
 * drafts: typed but not saved, by question. on: for a revision asked about, what the person really has.
 */
function blank() {
  return { waiting: [], refused: [], drafts: {}, on: {}, could: false };
}

export function kept() {
  if (!safe) return known;
  let now = null;
  try {
    now = localStorage.getItem(KEY);
  } catch {}
  if (now !== text) {
    text = now;
    try {
      known = { ...blank(), ...JSON.parse(now) };
    } catch {
      known = blank();
    }
  }
  return known;
}

export function keep(change) {
  const all = structuredClone(kept());
  change(all);
  known = all;
  try {
    text = JSON.stringify(all);
    localStorage.setItem(KEY, text);
    safe = true;
  } catch {
    safe = false;
  }
}

export const isSafe = () => safe;

/** What an answer is to. There is one answer to each. */
export const placeOf = ({ ask, q, row, revision }) => JSON.stringify([ask, q ?? null, row ?? null, revision ?? null]);

/** Keeps an answer until the server has it. `about` is what to call it if the question itself goes. */
export function put(answer, about) {
  const place = placeOf(answer);
  const others = (entry) => placeOf(entry.answer) !== place;
  keep((all) => {
    all.waiting = [...all.waiting.filter(others), { id: `${Date.now()} ${Math.random()}`, answer: { ...answer, at: new Date().toISOString() }, about }];
    all.refused = all.refused.filter(others);
  });
}

/** Takes back an answer that hasn't gone yet. */
export function drop(place) {
  keep((all) => (all.waiting = all.waiting.filter((e) => e.reply || placeOf(e.answer) !== place)));
}

export const waiting = () => kept().waiting.filter((entry) => !entry.reply);
export const held = (place) => kept().waiting.find((entry) => placeOf(entry.answer) === place);
export const refusedAt = (place) => kept().refused.find((entry) => placeOf(entry.answer) === place);

/** Says what became of answers. One that was changed while it was on its way has another id by now, and still waits. */
export function replied(entries, replies) {
  const said = new Map(entries.map((entry, n) => [entry.id, replies[n]]));
  keep((all) => {
    const refused = (entry) => said.get(entry.id)?.state === "refused";
    all.refused.push(...all.waiting.filter(refused).map((entry) => ({ ...entry, why: said.get(entry.id).why })));
    all.waiting = all.waiting.filter((entry) => !refused(entry)).map((entry) => (said.has(entry.id) ? { ...entry, reply: said.get(entry.id).state } : entry));
  });
}

/** Forgets what is in the data by now. `lost` says why an answer doesn't count although it was taken, or nothing. */
export function settled(ids, lost) {
  if (!ids.length) return;
  keep((all) => {
    for (const entry of all.waiting.filter((e) => ids.includes(e.id))) {
      const why = entry.reply === "older" && lost(entry.answer);
      if (why) all.refused.push({ ...entry, why });
    }
    all.waiting = all.waiting.filter((entry) => !ids.includes(entry.id));
  });
}

/** Changes what is typed but not saved. A draft with nothing in it goes. */
export function draft(place, more, about) {
  keep((all) => {
    const now = { ...all.drafts[place], ...more, about };
    if (now.typed == null && now.note == null) delete all.drafts[place];
    else all.drafts[place] = now;
  });
}
