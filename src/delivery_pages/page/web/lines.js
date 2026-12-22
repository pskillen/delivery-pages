// Draws the arrows that `route` decided on, once the browser has placed the boxes.

const SVG = "http://www.w3.org/2000/svg";
const GAP = 26; // Between rows, and what each arrow's end that runs along a gap adds to it.
const RUN = 6;
const CORNER = 5;
const HEAD = 5;

/** Makes room beside and between the rows for the lines to come. `rows` are elements, one for each routed row. */
export function makeRoom(net, rows, routes, narrow) {
  net.style.paddingLeft = `${margin(routes.left, narrow)}px`;
  net.style.paddingRight = `${margin(routes.right, narrow)}px`;
  rows.forEach((row, n) => {
    if (n < rows.length - 1) row.style.marginBottom = `${GAP + RUN * routes.gaps[n].length}px`;
  });
}

const margin = (lanes, narrow) => (lanes ? Math.min(8 + 9 * lanes, narrow ? 30 : 62) : 0);

/** Draws one net of boxes: the phases, or the steps in one. `boxes` maps a key to its element. */
export function drawLines(net, boxes, routes, narrow) {
  net.querySelector(":scope > svg")?.remove();
  if (!routes.near.length && !routes.far.length) return;
  const origin = net.getBoundingClientRect();
  const at = new Map();
  for (const [key, element] of boxes) {
    const r = element.getBoundingClientRect();
    const [left, right] = [r.left - origin.left, r.right - origin.left];
    at.set(key, { left, right, middle: (left + right) / 2, top: r.top - origin.top, bottom: r.bottom - origin.top });
  }
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("aria-hidden", "true");
  const add = (link, line, head) => {
    const path = document.createElementNS(SVG, "path");
    path.setAttribute("d", `${line}${head}`);
    [path.dataset.from, path.dataset.to] = link;
    svg.append(path);
  };

  for (const link of routes.near) {
    const [a, b] = link.map((key) => at.get(key));
    const [x, y, end] = [b.middle, a.bottom, b.top - 2];
    const half = (y + end) / 2;
    const line = Math.abs(a.middle - x) < 1 ? `M${x} ${y}V${end}` : `M${a.middle} ${y}C${a.middle} ${half} ${x} ${half} ${x} ${end}`;
    add(link, line, headDown(x, end));
  }

  const all = [...at.values()];
  for (const { side, slot, links } of routes.far) {
    const out = side === "right" ? 1 : -1;
    const edge = out > 0 ? Math.max(...all.map((b) => b.right)) : Math.min(...all.map((b) => b.left));
    const lanes = routes[side];
    const lane = edge + out * (8 + slot * Math.min(9, (margin(lanes, narrow) - 9) / lanes));
    for (const link of links) {
      const [a, b] = link.map((key) => at.get(key));
      const start = leave(link[0], a, side, routes.gaps);
      const end = enter(link[1], b, side, routes.gaps).reverse();
      const points = [...start, [lane, start.at(-1)[1]], [lane, end[0][1]], ...end];
      const [x, y] = end.at(-1);
      add(link, rounded(points), end.length === 1 ? headSide(x, y, out) : headDown(x, y));
    }
  }
  net.prepend(svg);
}

/** From the box towards the lane: its side, or down into the gap below. */
function leave(key, box, side, gaps) {
  const run = nth(gaps, `out ${side} ${key}`);
  if (run < 0) return [[box[side], box.bottom - inset(box)]];
  const y = box.bottom + 6 + RUN * run;
  return [[box.middle, box.bottom], [box.middle, y]];
}

/** From the box back towards the lane. */
function enter(key, box, side, gaps) {
  const run = nth(gaps, `in ${side} ${key}`);
  if (run < 0) return [[box[side] + (side === "right" ? 2 : -2), box.top + inset(box)]];
  const y = box.top - 12 - RUN * run;
  return [[box.middle, box.top - 2], [box.middle, y]];
}

const inset = (box) => Math.min(15, (box.bottom - box.top) / 3);

/** An end's place among those of its kind in its gap, or -1 if it uses none. */
function nth(gaps, end) {
  const kind = end.split(" ")[0];
  const gap = gaps.find((g) => g.includes(end));
  return gap ? gap.filter((e) => e.startsWith(`${kind} `)).indexOf(end) : -1;
}

function rounded(points) {
  let line = `M${points[0]}`;
  for (let n = 1; n < points.length - 1; n++) {
    const [before, corner, after] = points.slice(n - 1, n + 2);
    line += `L${towards(corner, before)}Q${corner} ${towards(corner, after)}`;
  }
  return `${line}L${points.at(-1)}`;
}

/** A point a little way from `a` to `b`, but never past half way. */
function towards(a, b) {
  const length = Math.hypot(b[0] - a[0], b[1] - a[1]);
  const share = length ? Math.min(CORNER / length, 0.5) : 0;
  return [a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share];
}

const headDown = (x, y) => `M${x - HEAD} ${y - HEAD}L${x} ${y}L${x + HEAD} ${y - HEAD}`;
const headSide = (x, y, out) => `M${x + out * HEAD} ${y - HEAD}L${x} ${y}L${x + out * HEAD} ${y + HEAD}`;
