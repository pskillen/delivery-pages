// The diagram: boxes in rows, with arrows drawn once they are in place.

import { h, plural } from "./dom.js";
import { arrange } from "./layout.js";
import { drawLines, makeRoom } from "./lines.js";

export const STATUS = {
  done: "Done",
  active: "Active",
  "needs-you": "Needs you",
  blocked: "Blocked",
  todo: "To do",
  parked: "Parked",
  dropped: "Dropped",
};
export const STAGE = { plan: "Plan", build: "Build", check: "Check", fix: "Fix" };

export const pill = (status) => h("span", { class: `pill ${status}` }, STATUS[status]);

/** Returns the element, and `lines`, to call whenever it is on the page and its size has changed. */
export function diagram(delivery, opened, columns, { open, show }) {
  const narrow = columns < 3;
  const plan = arrange(delivery, opened, columns);
  const nets = [];

  const box = (key, status, title, more, onclick, attributes) =>
    h(
      "button",
      { type: "button", class: `node ${status}`, "data-key": `box ${key}`, onclick, ...attributes },
      h("span", { class: "title" }, status === "done" && "✓ ", title),
      status !== "done" && h("span", { class: "sr" }, ` (${STATUS[status]})`),
      more,
    );
  const stepBox = (step, title) => box(step.id, step.status, title, details(step), () => show(step.id));

  function phaseBox(p) {
    if (p.form === "step") return stepBox(p.step, p.phase.title);
    if (p.form === "empty") return h("div", { class: "node todo" }, h("span", { class: "title" }, p.phase.title), h("small", {}, "No steps yet"));
    if (p.form === "folded") {
      const { status, title } = p.phase;
      const label = { done: "", parked: "Parked, ", dropped: "Dropped, " }[status];
      const count = label != null && h("small", {}, `${label}${plural(p.count, "step")}`);
      return box(p.id, status, title, count, () => open(p.id, true), { "aria-expanded": "false" });
    }
    const boxes = new Map();
    const rows = p.rows.map((row) =>
      h(
        "div",
        { class: "row" },
        row.map((b) => {
          const element = b.step
            ? stepBox(b.step, b.step.title)
            : box(b.key, "done", `${b.done} steps done`, h("small", {}, "tap to open"), () => open(b.key, true), { "aria-expanded": "false" });
          boxes.set(b.key, element);
          return element;
        }),
      ),
    );
    const net = h("div", { class: "net" }, rows);
    makeRoom(net, rows, p.routes, narrow);
    nets.push({ net, boxes, routes: p.routes });
    const heading = { type: "button", class: "pt", "data-key": `box ${p.id}`, "aria-expanded": "true", onclick: () => open(p.id, false) };
    return h("div", { class: "ph" }, h("button", heading, p.phase.title, h("span", {}, "fold")), net);
  }

  const boxes = new Map();
  const phase = (p) => {
    const element = phaseBox(p);
    return [element, p.phase.milestone && h("div", { class: "ms" }, h("span", {}, "⚑ ", p.phase.milestone))];
  };
  const rows = plan.rows.map(({ key, lines }) => {
    const alone = lines.length === 1 && lines[0].length === 1;
    const parts = alone
      ? phase(lines[0][0])
      : [
          h(
            "div",
            { class: "band" },
            h("div", { class: "bl" }, "At the same time"),
            lines.map((line) => h("div", { class: "line" }, line.map((p) => h("div", { class: `cell w${p.width}` }, phase(p))))),
          ),
        ];
    boxes.set(key, parts[0]);
    return h("div", { class: "step-row" }, parts);
  });
  const top = h("div", { class: "net", id: "dia" }, rows);
  makeRoom(top, rows, plan.routes, narrow);
  nets.push({ net: top, boxes, routes: plan.routes });

  const lines = () => nets.forEach((n) => drawLines(n.net, n.boxes, n.routes, narrow));
  return { element: top, lines };
}

/** What a step's box says under its title: its stages while it is under way, or what stopped it. */
function details(step) {
  const held = { blocked: step.blocked_by, parked: "Parked", dropped: "Dropped" }[step.status];
  if (held) return h("small", { class: "clamp" }, step.status === "blocked" && h("b", {}, "Blocked: "), held);
  if (!step.stages) return null;
  if (step.status === "done") return step.rounds > 0 && h("small", {}, `fixed ×${step.rounds}`);
  if (step.status !== "active") return null;
  return [
    h("span", { class: "sg" }, step.stages.map(([name, state]) => stage(name, state, step.rounds))),
    step.failure && h("small", { class: "clamp" }, h("b", {}, "Check found: "), step.failure),
  ];
}

function stage(name, state, rounds) {
  const mark = { done: "✓ ", failed: "✗ " }[state];
  const spoken = { active: " now", failed: " failed", todo: " to do" }[state];
  const label = `${STAGE[name]}${name === "fix" ? ` ${rounds}` : ""}`;
  return h("span", { class: `stage ${state}` }, mark, label, spoken && h("span", { class: "sr" }, spoken, ","));
}
