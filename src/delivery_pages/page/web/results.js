// What was found: how the latest revision is doing, and every answer by revision. It only reads.

import { h, shortWhen } from "./dom.js";
import { counted, isOdd, mentioned, noticedOn, results, wasFine, wasTested } from "./testing.js";
import { waiting } from "./unsent.js";

export const WIDE = matchMedia("(min-width: 900px)");
const COLUMNS = 3;
const MORE = { "ok-waiting": " (not sent yet)", "ok-lapsed": " (no longer counts)" };

export const mark = (x) => h("span", { class: `ans ${x?.standing ?? "none"}` }, x ? `${x.said}${MORE[x.standing] ?? ""}` : "Not yet");

const tested = (d) => d.revisions.filter((r) => wasTested(d, r.id)).slice(-COLUMNS);
const groups = (list, by) => [...new Set(list.map(by))].map((key) => [key, list.filter((one) => by(one) === key)]);
const fineBefore = (n) => n > 0 && ` ${n} ${n === 1 ? "was" : "were"} fine before, so ${n === 1 ? "it wasn't" : "they weren't"} asked again.`;

/** On the overview: how the latest revision that was tried is doing. */
export function resultsCard(d) {
  const rev = tested(d).at(-1)?.id;
  if (!rev) return null;
  const all = results(d, rev);
  const noticed = noticedOn(d, rev);
  const { text, fine } = counted(d, rev);
  const odd = groups(all.filter((r) => isOdd(r.answer)), (r) => r.q);
  return h(
    "section",
    { class: "card" },
    h("h2", {}, `How ${rev} is doing`),
    h("p", {}, `${text}.`, fineBefore(fine)),
    odd.map(([q, rows]) => {
      const notes = [...new Set(rows.map((r) => r.answer.note).filter(Boolean))];
      const marks = rows.map((r) => h("span", {}, r.row.name && `${r.row.name} `, mark(r.answer)));
      return h("div", { class: "found" }, h("div", {}, q.text), h("div", { class: "marks" }, marks), notes.map((n) => h("q", {}, n)));
    }),
    noticed.map((n) => h("div", { class: "found" }, h("div", { class: "mut" }, "You also noticed"), h("q", {}, n.note))),
    h("div", { class: "line2" }, h("a", { class: "btn", "data-key": "results", href: "#results" }, "All results ›"), h("span", { class: "mut" }, readBy(d, all, noticed))),
  );
}

function readBy(d, all, noticed) {
  if (waiting().length) return "Not all sent yet";
  const answers = [...all.map((r) => r.answer).filter(Boolean), ...noticed];
  if (answers.every((a) => a.from_chat)) return "From chat";
  const asks = d.asks.filter((ask) => all.some((r) => r.ask === ask && r.answer));
  const read = asks.map((a) => a.guided.read).filter(Boolean).sort();
  if (asks.some((a) => a.guided.unread) || noticed.some((n) => n.unread)) return read.length ? "Not all read by an agent yet" : "No agent has read this yet";
  return read.length ? `Read by the agent ${shortWhen(read.at(-1))}` : "Read by the agent";
}

export function resultsPage(d) {
  const shown = tested(d);
  const each = shown.map((r) => results(d, r.id));
  const rows = (each[0] ?? []).map((r, n) => ({ ...r, on: each.map((all) => all[n].answer) })).filter((r) => r.on.some(Boolean) || r.ask.state === "open");
  return [
    h("h1", { tabindex: "-1" }, "Results by revision"),
    !shown.length && h("p", {}, "There are no results yet."),
    shown.length > 0 &&
      h(
        "section",
        { class: "card" },
        [...shown].reverse().map(({ id, title }) => {
          const { text, fine } = counted(d, id);
          return h("div", { class: "found" }, h("div", {}, h("b", {}, id), title && h("span", { class: "mut" }, ` · ${title}`)), h("div", {}, `${text}.`, fine > 0 && ` ${fine} fine before.`));
        }),
      ),
    groups(rows, (r) => r.ask).map(([ask, mine]) => h("section", { class: "card tight" }, h("h2", {}, ask.text), WIDE.matches ? table(shown, mine) : list(shown, mine))),
  ];
}

function without({ ask, row }, rev) {
  if (wasFine(ask, row, rev)) return "Fine before";
  return ask.guided.revision === rev && row.asked && ask.state === "open" ? "Not yet" : "Not asked";
}

function table(shown, rows) {
  const cell = (r, x, rev) => h("td", {}, x ? [mark(x), x.note && h("q", {}, x.note)] : h("span", { class: "mut" }, without(r, rev)));
  return h(
    "table",
    { class: "by" },
    h("thead", {}, h("tr", {}, h("th", {}, h("span", { class: "sr" }, "Question")), shown.map((s) => h("th", {}, s.id)))),
    h("tbody", {}, rows.map((r) => h("tr", {}, h("td", {}, r.q.text, r.row.name && h("b", {}, ` ${r.row.name}`)), shown.map((s, n) => cell(r, r.on[n], s.id))))),
  );
}

/** A phone has no room for columns, so each answer is followed by what it was before. */
function list(shown, rows) {
  return groups(rows, (r) => r.q).map(([q, mine]) =>
    h(
      "div",
      { class: "found" },
      h("div", {}, q.text),
      mine.map((r) => {
        const had = shown.map((s, n) => [s.id, r.on[n]]).filter(([, x]) => x).reverse();
        const name = r.row.name && h("span", { class: "rowname" }, r.row.name);
        if (!had.length) return h("div", { class: "marks" }, name, h("span", { class: "mut" }, "Not yet"));
        const [[rev, x], was] = had;
        return h("div", {}, h("div", { class: "marks" }, name, mark(x), h("span", { class: "mut" }, `on ${rev}`, was && `, was ${mentioned(q, was[1])}`)), x.note && h("q", {}, x.note));
      }),
    ),
  );
}
