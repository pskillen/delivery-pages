// Says how the answers on this phone are doing, and keeps those that can't count from being lost unnoticed.

import { button, live, may, page, route } from "./common.js";
import { h, plural } from "./dom.js";
import { isBusy, passes, reason, tryAgain, WHY } from "./sending.js";
import { noteLeft, same } from "./testing.js";
import { isSafe, keep, kept, waiting } from "./unsent.js";

/** For a corner of the screen. */
export function sent(list) {
  const n = waiting().length;
  const failed = n > 0 && (reason() || !isBusy());
  const notes = list.filter((i) => noteLeft(i) != null).length;
  const text = failed ? `${n} not sent yet` : n ? "Sending…" : notes ? (notes === 1 ? "Note not sent" : `${notes} notes not sent`) : list.some((i) => i.answers.some(Boolean)) ? "✓ Sent" : "";
  return h("span", { class: `saved ${n || notes ? "held" : ""}`, "data-key": "sent" }, text);
}

/** What stands in the way. `brief` is for where there is little room: only if the person has to do something. */
export function waitingNote(brief = false) {
  const n = waiting().length;
  const why = reason();
  if (!n || (isSafe() && (!why || (brief && why !== "sign-in" && passes(why))))) return null;
  const answers = plural(n, "answer");
  const where = isSafe() ? `${answers} ${n === 1 ? "is" : "are"} kept on this phone.` : `${answers} can't be kept on this phone, so leave this page open.`;
  const then = why && why !== "sign-in" && passes(why) && "They go by themselves later, while this page is open.";
  const act =
    why === "sign-in"
      ? button({ class: "btn", onclick: () => location.reload() }, `Sign in again to send ${answers}`)
      : why && !passes(why) && page.data()?.answering.may && button({ class: "btn", onclick: tryAgain }, "Try again");
  return h("div", { class: "note", "data-key": "waiting" }, [why && WHY[why][0], where, then].filter(Boolean).join(" "), " ", act);
}

let failed = false;

/** After a request: what a screen reader says about it. That it failed is said once, however often it is tried. */
export function tell(entries, replies) {
  const again = failed && !replies;
  failed = !replies;
  if (again) return;
  if (failed) return page.say(`Not sent yet. ${WHY[reason()]?.[0] ?? ""}`);
  const refused = replies.filter((r) => r.state === "refused").length;
  if (refused) return page.say(`${plural(refused, "answer")} not taken.`);
  page.say(entries.length === 1 ? `Sent: ${entries[0].about.said}` : `${entries.length} answers sent.`);
}

/** Why an answer that was sent doesn't count, if what counts is something else. */
export function lost(d, { ask: name, q: id, row: rowName = null, revision = null, value = null, missed = null, note = null }) {
  const ask = d.asks.find((a) => a.id === name && a.guided);
  const q = ask?.guided.questions.find((one) => one.id === id);
  const row = q?.rows.find((r) => r.name === rowName);
  if (!row) return null;
  const there = same(revision, ask.guided.revision) ? row.answer : row.others.find((a) => same(a.revision, revision));
  if (!there || (there.value === value && there.missed === missed && there.note === note)) return null;
  if (q.kind === "ok" && value === "yes") return `“${there.said}” was given at about the same time or later, so this isn't an OK. If you mean yes, say so again`;
  return `a later answer was there already: ${there.said}`;
}

/** All that can't be sent, with the reason. */
export function notTaken() {
  const d = page.data();
  const { refused, drafts } = kept();
  const why = reason();
  const lines = refused.map((e) => ({ ...e, why: `Not taken: ${e.why}.` }));
  if (why && !passes(why)) lines.push(...waiting().map((e) => ({ ...e, why: `Not sent: ${WHY[why][0]}` })));
  const places = may(d) ? live(route()[2]).map((i) => i.place) : [];
  for (const [place, { typed, note, about }] of Object.entries(drafts)) {
    const said = [typed, note].filter((text) => text?.trim()).join(". ");
    if (said && !places.includes(place)) lines.push({ id: place, about: { ...about, said }, why: "Typed, but not saved as an answer." });
  }
  if (!lines.length) return null;
  const text = lines.map(({ about, why }) => `${about.ask}. ${about.q} ${about.said}. (${why})`).join("\n");
  const remove = () => {
    const gone = lines.map((l) => l.id);
    keep((all) => {
      all.refused = all.refused.filter((e) => !gone.includes(e.id));
      all.waiting = all.waiting.filter((e) => !gone.includes(e.id));
      for (const id of gone) delete all.drafts[id];
    });
    page.draw();
  };
  return h(
    "section",
    { class: "card", "data-key": "not taken" },
    h("h2", {}, "These don't count"),
    lines.map((l) => h("div", { class: "found" }, h("div", {}, l.about.q), h("q", {}, l.about.said), h("div", { class: "mut" }, l.why))),
    h("div", { class: "line2" }, copyButton("btn", text, "Copy them"), button({ class: "btn", onclick: remove }, "Remove from this phone")),
  );
}

let copied = null;
let byHand = null;
export const forgetCopy = () => (copied = byHand = null);

/** A button that copies, and shows the text to copy by hand where a page may not. */
export function copyButton(kind, text, label) {
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      copied = text;
      page.say("Copied");
    } catch {
      byHand = text;
      page.say("This browser doesn't let the page copy.");
    }
    page.draw();
  };
  return [
    button({ class: kind, "data-key": `copy ${label}`, onclick: copy }, copied === text ? "Copied" : label),
    byHand === text && h("div", { class: "note", "data-key": `by hand ${label}` }, "This browser doesn't let the page copy. Hold your finger on this text and copy it: ", h("span", { class: "by-hand" }, text)),
  ];
}
