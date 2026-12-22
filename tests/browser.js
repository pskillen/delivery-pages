// Run inside the page. Returns what is wrong with what is drawn, measured rather than judged by eye.
() => {
  const wrong = [];
  const name = (e) => e.dataset?.key ?? `${e.className} ${e.textContent.slice(0, 20)}`;
  if (document.documentElement.scrollWidth > innerWidth) wrong.push(`the page is ${document.documentElement.scrollWidth} wide`);
  const diagram = document.getElementById("dia");
  if (!diagram) return wrong;

  const limits = diagram.getBoundingClientRect();
  const boxes = [...diagram.querySelectorAll(".node, .ph, .band")].map((e) => ({ e, r: e.getBoundingClientRect() }));
  boxes.forEach(({ e, r }, n) => {
    if (r.left < limits.left - 0.5 || r.right > limits.right + 0.5) wrong.push(`${name(e)} sticks out`);
    for (const { e: other, r: o } of boxes.slice(n + 1)) {
      if (e.contains(other) || other.contains(e)) continue;
      const apart = r.right <= o.left + 0.5 || o.right <= r.left + 0.5 || r.bottom <= o.top + 0.5 || o.bottom <= r.top + 0.5;
      if (!apart) wrong.push(`${name(e)} overlaps ${name(other)}`);
    }
  });
  for (const e of diagram.querySelectorAll(".node, .stage, .ms, .pt")) {
    if (e.scrollWidth > e.clientWidth + 1) wrong.push(`${name(e)} has text wider than itself`);
  }

  const texts = document.createTreeWalker(document.querySelector(".dia-c"), NodeFilter.SHOW_TEXT);
  while (texts.nextNode()) {
    const e = texts.currentNode.parentElement;
    if (e.closest(".sr") || !texts.currentNode.data.trim()) continue;
    const size = parseFloat(getComputedStyle(e).fontSize);
    if (size < 15) wrong.push(`"${texts.currentNode.data}" is ${size}px`);
  }

  for (const svg of diagram.parentElement.querySelectorAll(".net > svg")) {
    const net = svg.parentElement;
    const { left, top } = svg.getBoundingClientRect();
    // Lines between phases must also keep out of whole phases. Those inside one run between its steps.
    const solid = net === diagram ? boxes : boxes.filter(({ e }) => e.matches(".node"));
    const frame = (net === diagram ? diagram.closest(".card") : net.closest(".ph")).getBoundingClientRect();
    const seen = new Set();
    for (const path of svg.querySelectorAll("path")) {
      const label = `the line from ${path.dataset.from} to ${path.dataset.to}`;
      if (seen.has(label)) wrong.push(`${label} is drawn twice`);
      seen.add(label);
      const length = path.getTotalLength();
      for (let at = 0; at <= length; at += 1.5) {
        const p = path.getPointAtLength(at);
        const [x, y] = [p.x + left, p.y + top];
        const hit = solid.find(({ r }) => x > r.left + 1 && x < r.right - 1 && y > r.top + 1 && y < r.bottom - 1);
        if (hit) {
          wrong.push(`${label} crosses ${name(hit.e)}`);
          break;
        }
        if (x < frame.left + 1 || x > frame.right - 1) {
          wrong.push(`${label} leaves its frame`);
          break;
        }
      }
      if (net === diagram) continue;
      const [from, to] = [path.dataset.from, path.dataset.to].map((key) => net.querySelector(`[data-key="box ${key}"]`).getBoundingClientRect());
      const start = path.getPointAtLength(0);
      const near = (r, x, y) => x > r.left - 4 && x < r.right + 4 && y > r.top - 4 && y < r.bottom + 4;
      if (!near(from, start.x + left, start.y + top)) wrong.push(`${label} starts away from its box`);
      const tip = path.getAttribute("d").match(/L([-\d.]+) ([-\d.]+)L[-\d. ]+$/); // The point of the arrowhead.
      if (!near(to, +tip[1] + left, +tip[2] + top)) wrong.push(`${label} ends away from its box`);
    }
  }
  return wrong;
};
