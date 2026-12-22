// Sends the answers that this phone holds, one request at a time, and says in plain words why it can't.

import { keep, kept, replied, settled, waiting } from "./unsent.js";

const PATIENCE = 40_000; // The server itself may wait 20 seconds for its turn.
const TYPING = 1200;

/** Why answers can't be sent, and whether that passes by itself. */
export const WHY = {
  "no-signal": ["No signal, or the server can't be reached.", true],
  "sign-in": ["Your sign-in has ended.", true],
  "try-again": ["The server can't take them just now, and is asked again in a moment.", true],
  broken: ["The delivery's record has a mistake that an agent has to mend first.", true],
  twice: ["Two deliveries have this address, and an agent has to rename one first.", true],
  off: ["Answering on this page has been turned off.", false],
  "not-you": ["You may not answer here. Another person may be signed in, or this is another computer than the one allowed.", false],
  finished: ["This delivery is finished, so it takes no more answers.", false],
  archived: ["This delivery is finished and its folder has gone, so it takes no more answers.", false],
  gone: ["This delivery isn't here any more.", false],
  full: ["This delivery's record is full, so it takes no more answers.", false],
  elsewhere: ["The server doesn't know this page as its own. Open it at its usual address.", false],
  address: ["The page isn't set up to be opened at this address. Open it at its usual one.", false],
  unclear: ["The server couldn't make sense of what this page sent. Load the page again.", false],
};
export const passes = (code) => WHY[code]?.[1] ?? true;

let most = 20; // Answers in one request. Even the longest fit in what the server takes.
let busy = false;
let trouble = null; // A name in WHY.
let timer;
let given = { may: false, why_not: null };
let changed = () => {};

export function setUp(whenChanged) {
  changed = whenChanged;
}

/** Why what waits isn't being sent, if there is a reason. */
export const reason = () => (given.may ? trouble : (given.why_not ?? trouble ?? "no-signal"));
export const isBusy = () => busy;

/** Whether the reply comes from a sign-in page in between, and not from this server. */
export const isSignIn = (reply) =>
  reply.type === "opaqueredirect" || [401, 403].includes(reply.status) || (reply.ok && !isJson(reply));
const isJson = (reply) => (reply.headers.get("content-type") ?? "").startsWith("application/json");

/** What an answer that has had its reply is known by, to be forgotten when data asked for after this has come. */
export const answeredBefore = () => kept().waiting.filter((e) => e.reply).map((e) => e.id);

/** There is new data, so there is a signal. */
export function loaded(answering, ids, lost) {
  if (JSON.stringify(answering) !== JSON.stringify(given)) trouble = null; // What stood in the way may have gone.
  given = answering;
  settled(ids, lost);
  if (!waiting().length) trouble = null;
  if (given.may && !kept().could) keep((all) => (all.could = true));
  if (!trouble || passes(trouble)) send();
}

/** There is no data, for this reason. */
export function cut(code) {
  if (!trouble || passes(trouble)) trouble = code;
}

export function sendSoon() {
  clearTimeout(timer);
  timer = setTimeout(send, TYPING);
}

export function tryAgain() {
  trouble = null;
  send();
}

export async function send() {
  clearTimeout(timer);
  const entries = waiting().slice(0, most);
  if (busy || !given.may || !entries.length) return;
  busy = true;
  const [code, replies] = await post(entries.map((entry) => entry.answer));
  busy = false;
  if (code === "too-large" && most > 1) {
    most = Math.ceil(most / 2);
    return send();
  }
  trouble = code === "too-large" ? "unclear" : code;
  if (replies) replied(entries, replies);
  changed(entries, replies);
  if (!trouble && waiting().length) send();
}

/** Has the results file written again. */
export const writeFile = () => post([]);

/** What stood in the way, or the reply to each answer. */
async function post(answers) {
  try {
    const reply = await fetch("answers", {
      method: "POST",
      redirect: "manual", // Otherwise an ended sign-in looks like having no signal.
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sent: new Date().toISOString(), answers }),
      signal: AbortSignal.timeout(PATIENCE),
    });
    const said = reply.type !== "opaqueredirect" && isJson(reply) ? await reply.json() : null;
    if (said?.answers?.length === answers.length) return [null, said.answers];
    if (said?.code) return [said.code in WHY || said.code === "too-large" ? said.code : "unclear"];
    if (reply.status === 421) return ["address"];
    return [isSignIn(reply) ? "sign-in" : "no-signal"];
  } catch {
    return ["no-signal"];
  }
}
