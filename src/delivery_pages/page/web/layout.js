// Decides what the diagram shows and where: which phases fold, what shares a row, and which way each arrow goes.
// Nothing here touches the page or measures anything.

const LIVE = ["needs-you", "blocked", "active"];
const SETTLED = ["done", "parked", "dropped"];
const MOST_DONE = 3; // More finished steps than this, in a phase that isn't finished, fold into one box.

export const stepsIn = (delivery, phase) => delivery.steps.filter((step) => step.phase === phase.id);

/** Whether a phase starts open: when it has begun and isn't over. */
export function startsOpen(phase, steps) {
  if (LIVE.includes(phase.status)) return true;
  return steps.some((s) => SETTLED.includes(s.status)) && steps.some((s) => !SETTLED.includes(s.status));
}

/** Whether a phase's finished steps fold into one box, unless the reader has opened them. */
export function foldsDone(steps) {
  const done = steps.filter((s) => s.status === "done").length;
  return done > MOST_DONE && done < steps.length;
}

/**
 * The whole diagram, as rows from top to bottom. A row holds one phase, or several that can run at the same time, laid
 * out in lines. `opened` maps a phase, or "<phase>:done" for its finished steps, to what the reader chose.
 */
export function arrange(delivery, opened, columns) {
  const { phases, steps } = delivery;
  const phaseOf = new Map(steps.map((s) => [s.id, s.phase]));
  const links = steps.flatMap((s) => s.after.map((a) => [phaseOf.get(a), s.phase])).filter(([a, b]) => a !== b);
  const planned = phases.filter((p) => steps.some((s) => s.phase === p.id));
  const ranks = byDepth(planned.map((p) => p.id), links);
  // A phase without steps waits on nothing we know of. It goes last, rather than beside the first.
  const empty = phases.filter((p) => !planned.includes(p)).map((p) => [p.id]);

  const shown = new Map(phases.map((p) => [p.id, showPhase(p, stepsIn(delivery, p), opened, columns)]));
  const rows = [...ranks, ...empty].map((ids, n) => ({ key: `row-${n}`, lines: pack(ids.map((id) => shown.get(id)), columns) }));
  const rowOf = new Map(rows.flatMap((row) => row.lines.flat().map((p) => [p.id, row.key])));
  // Several phases in one row may wait on the same row. One arrow says so.
  const between = new Map(reduce(links).map(([a, b]) => [rowOf.get(a), rowOf.get(b)]).map((link) => [link.join(), link]));
  return { rows, routes: route(rows.map((row) => [row.key]), [...between.values()]) };
}

function showPhase(phase, steps, opened, columns) {
  const base = { id: phase.id, phase, count: steps.length, width: 1 };
  if (steps.length === 0) return { ...base, form: "empty" };
  if (steps.length === 1) return { ...base, form: "step", step: steps[0] };
  if (!(opened[phase.id] ?? startsOpen(phase, steps))) return { ...base, form: "folded" };

  const done = steps.filter((s) => s.status === "done").map((s) => s.id);
  const fold = `${phase.id}:done`;
  const folds = foldsDone(steps) && !opened[fold];
  const name = (id) => (folds && done.includes(id) ? fold : id);
  const boxes = steps.filter((s) => name(s.id) === s.id).map((s) => ({ key: s.id, step: s }));
  if (folds) boxes.unshift({ key: fold, done: done.length });

  const inside = new Set(steps.map((s) => s.id));
  const links = boxes.flatMap((b) => (b.step?.after ?? []).filter((a) => inside.has(a)).map((a) => [name(a), b.key]));
  const byKey = new Map(boxes.map((b) => [b.key, b]));
  const rows = byDepth([...byKey.keys()], links).flatMap((keys) => chunks(keys, columns));
  return {
    ...base,
    form: "open",
    width: Math.max(...rows.map((row) => row.length)),
    rows: rows.map((row) => row.map((key) => byKey.get(key))),
    routes: route(rows, reduce(links)),
  };
}

/** Lines of phases with at most `columns` boxes abreast. On a phone an open phase has a line to itself. */
function pack(phases, columns) {
  const lines = [];
  let room = 0;
  for (const phase of phases) {
    const width = phase.form === "open" && columns < 3 ? columns : phase.width;
    if (width > room) {
      lines.push([]);
      room = columns;
    }
    lines.at(-1).push(phase);
    room -= width;
  }
  return lines;
}

const chunks = (list, size) => Array.from({ length: Math.ceil(list.length / size) }, (_, n) => list.slice(n * size, (n + 1) * size));

function parentsOf(links) {
  const parents = new Map();
  for (const [a, b] of links) parents.set(b, (parents.get(b) ?? new Set()).add(a));
  return parents;
}

/** Keys grouped so that each comes in the first group after everything it waits on. */
export function byDepth(keys, links) {
  const parents = parentsOf(links);
  const depths = new Map();
  const depth = (key) => {
    if (!depths.has(key)) depths.set(key, Math.max(-1, ...[...(parents.get(key) ?? [])].map(depth)) + 1);
    return depths.get(key);
  };
  const groups = [];
  for (const key of keys) (groups[depth(key)] ??= []).push(key);
  return groups;
}

/** The links without repeats or any that the others already imply: with A to B and B to C, A to C says nothing new. */
export function reduce(links) {
  const parents = parentsOf(links);
  const before = new Map();
  const ancestors = (key) => {
    if (!before.has(key)) {
      const direct = [...(parents.get(key) ?? [])];
      before.set(key, new Set([...direct, ...direct.flatMap((p) => [...ancestors(p)])]));
    }
    return before.get(key);
  };
  return [...parents].flatMap(([b, direct]) =>
    [...direct].filter((a) => ![...direct].some((other) => ancestors(other).has(a))).map((a) => [a, b]),
  );
}

/**
 * How the arrows go. `near` ones join neighbouring rows, through the gap between them. The others would cross a box, so
 * they run down a lane beside the rows. Lanes are shared by arrows with the same start, or the same end.
 *
 * An arrow leaves or enters at the side of its box when that is the outermost in its row, and otherwise through the gap
 * below or above it. `gaps[n]` lists the ends that use the gap under row n, so that room can be made for them.
 */
export function route(rows, links) {
  const place = new Map(rows.flatMap((row, n) => row.map((key, i) => [key, { row: n, left: i === 0, right: i === row.length - 1 }])));
  const near = [];
  const far = [];
  for (const link of links) (place.get(link[1]).row - place.get(link[0]).row === 1 ? near : far).push(link);

  const leaving = new Map();
  for (const [a] of far) leaving.set(a, (leaving.get(a) ?? 0) + 1);
  const bundles = new Map();
  const busy = { left: 0, right: 0 };
  for (const link of far) {
    const [a, b] = link;
    const trunk = leaving.get(a) > 1 ? `from ${a}` : `to ${b}`;
    const cost = (side) => (place.get(a)[side] ? 0 : 1) + (place.get(b)[side] ? 0 : 1);
    const used = (side) => (bundles.has(`${side} ${trunk}`) ? 0 : 1 + busy[side]);
    const side = (cost("left") - cost("right") || used("left") - used("right")) < 0 ? "left" : "right";
    const key = `${side} ${trunk}`;
    if (!bundles.has(key)) {
      bundles.set(key, { side, links: [], from: Infinity, to: 0 });
      busy[side] += 1;
    }
    const bundle = bundles.get(key);
    bundle.links.push(link);
    bundle.from = Math.min(bundle.from, place.get(a).row);
    bundle.to = Math.max(bundle.to, place.get(b).row);
  }

  const gaps = rows.map(() => []);
  const lanes = { left: [], right: [] }; // For each lane, the bundles in it, none beside another.
  for (const bundle of [...bundles.values()].sort((x, y) => x.to - x.from - (y.to - y.from))) {
    const side = lanes[bundle.side];
    let slot = side.findIndex((lane) => lane.every((other) => other.to < bundle.from || other.from > bundle.to));
    if (slot < 0) slot = side.push([]) - 1;
    side[slot].push(bundle);
    bundle.slot = slot;
    for (const [a, b] of bundle.links) {
      if (!place.get(a)[bundle.side]) use(gaps[place.get(a).row], `out ${bundle.side} ${a}`);
      if (!place.get(b)[bundle.side]) use(gaps[place.get(b).row - 1], `in ${bundle.side} ${b}`);
    }
  }
  return { near, far: [...bundles.values()], gaps, left: lanes.left.length, right: lanes.right.length };
}

const use = (gap, end) => gap.includes(end) || gap.push(end);
