// What opens when the reader taps a step: everything the record knows about it.

import { h, when } from "./dom.js";
import { pill, STAGE } from "./diagram.js";

const capital = (text) => text[0].toUpperCase() + text.slice(1);

/** A document in a list. `root` leads from this page to the delivery's own address. */
export function docRow(delivery, doc) {
  const step = delivery.steps.find((s) => s.id === doc.step);
  const phase = delivery.phases.find((p) => p.id === step.phase);
  const state = doc.state === "review" ? "waiting for you" : doc.state === "draft" && doc.reader === "agents" ? "for agents" : doc.state;
  const older = doc.approved && doc.approved !== doc.version;
  return h(
    "a",
    { class: "doc", href: `docs/${doc.id}`, "data-key": `doc ${doc.id}` },
    h("span", { class: "t" }, doc.title),
    h("span", { class: "mut" }, `v${doc.version}`),
    h("span", { class: "mut" }, `${capital(doc.kind)} · ${phase.title}`),
    h("span", { class: "mut" }, state),
    older && h("span", { class: "mut wide" }, `You approved version ${doc.approved}; this is version ${doc.version}.`),
  );
}

export function stepSheet(delivery, step) {
  const phase = delivery.phases.find((p) => p.id === step.phase);
  const asks = delivery.asks.filter((a) => a.step === step.id && a.state !== "withdrawn");
  const docs = delivery.docs.filter((d) => d.step === step.id || asks.some((a) => a.doc === d.id));
  const waits = step.after.map((id) => delivery.steps.find((s) => s.id === id).title);
  return [
    pill(step.status),
    h("h2", { id: "sheet-title" }, step.title),
    h("div", { class: "mut" }, phase.title),
    asks.map(ask),
    step.outcome && h("p", {}, step.outcome),
    h(
      "dl",
      {},
      step.status === "blocked" && entry("Blocked by", [step.blocked_by]),
      step.failure && entry("Check found", [step.failure]),
      entry("Waits on", waits),
      step.stages && entry("Stages", step.stages.map((s) => stageLine(s, step.rounds))),
      entry("Agents", [...new Set(step.runs.map(agent))]),
      step.external && entry("Owned by", [owner(step)]),
      entry("PRs", step.prs.map(pullRequest)),
      step.changed && entry("Changed", [when(step.changed)]),
    ),
    docs.map((d) => docRow(delivery, d)),
  ];
}

const entry = (name, values) => values.length > 0 && [h("dt", {}, name), h("dd", {}, values.map((v) => h("div", {}, v)))];

function ask(a) {
  return h(
    "div",
    { class: "asked" },
    h("p", {}, h("b", {}, a.text), a.why && [h("br"), a.why]),
    a.state === "open" && a.recommend && h("p", {}, "Recommended: ", h("b", {}, a.recommend)),
    a.answer && h("p", {}, "You answered: ", h("b", {}, a.answer)),
  );
}

function stageLine([name, state], rounds) {
  const said = { done: "done", active: "now", todo: "to do", failed: "failed" }[state];
  return `${STAGE[name]}: ${said}${name === "fix" ? `, round ${rounds}` : ""}`;
}

/** An agent by the most telling thing it did: whoever planned and built is the builder. */
function agent(run) {
  const roles = { build: "Builder", check: "Checker", fix: "Fixer", plan: "Planner" };
  const did = Object.keys(roles).find((stage) => run.did.includes(stage));
  return did ? `${roles[did]}: ${run.agent}` : run.agent;
}

function owner(step) {
  if (!step.external_known) return step.external;
  return h("a", { href: `../../${step.external}/` }, step.external);
}

function pullRequest(url) {
  const number = url.match(/\/(?:pull|merge_requests)\/(\d+)/)?.[1];
  return h("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, number ? `#${number}` : "Pull request");
}
