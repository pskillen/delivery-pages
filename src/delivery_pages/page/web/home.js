// How the list of all deliveries is grouped and sorted, which this device remembers.

import { h } from "./dom.js";

const KEY = "delivery-pages.home";
// The first of each is the default.
const CHOICES = {
  group: { label: "Group by", options: { status: "Status", repo: "Repo", none: "None" } },
  sort: { label: "Sort by", options: { updated: "Last updated", name: "Name" } },
};

const { compare } = new Intl.Collator("en", { sensitivity: "base" });
const SORTS = {
  updated: (a, b) => new Date(b.updated) - new Date(a.updated),
  name: (a, b) => compare(a.delivery, b.delivery),
};

const chosen = remembered();

function remembered() {
  let kept = null;
  try {
    kept = JSON.parse(localStorage.getItem(KEY));
  } catch {} // No storage: the choice lasts until the page is closed.
  return Object.fromEntries(
    Object.entries(CHOICES).map(([name, { options }]) => {
      const known = Object.keys(options);
      return [name, known.includes(kept?.[name]) ? kept[name] : known[0]];
    }),
  );
}

/** What the rows are grouped by. */
export const groupedBy = () => chosen.group;

/** The two lists to choose from. `draw` is called after a choice. */
export function pickers(draw) {
  const picker = ([name, { label, options }]) => {
    const pick = (event) => {
      chosen[name] = event.target.value;
      try {
        localStorage.setItem(KEY, JSON.stringify(chosen));
      } catch {}
      draw();
    };
    const option = ([value, text]) => h("option", { value, selected: value === chosen[name] }, text);
    return h("label", {}, label, h("select", { "data-key": `${name} by`, onchange: pick }, Object.entries(options).map(option)));
  };
  return h("div", { class: "pickers", "data-key": "pickers" }, Object.entries(CHOICES).map(picker));
}

/** [title, rows] for each group that has any, in order. */
export function groups(deliveries) {
  // Rows that compare the same stay in the server's order: by repo, then by name.
  const sorted = deliveries.toSorted((a, b) => Boolean(a.finished) - Boolean(b.finished) || SORTS[chosen.sort](a, b));
  if (chosen.group === "none") return sorted.length ? [["All", sorted]] : [];
  if (chosen.group === "repo") {
    const repos = [...new Set(deliveries.map((d) => d.repo))].sort(compare);
    return repos.map((repo) => [repo, sorted.filter((d) => d.repo === repo)]);
  }
  const status = (d) => (d.finished ? "Finished" : d.asks ? "Needs you" : d.on_hold ? "On hold" : "Working");
  return ["Needs you", "Working", "On hold", "Finished"]
    .map((title) => [title, sorted.filter((d) => status(d) === title)])
    .filter(([, rows]) => rows.length);
}
