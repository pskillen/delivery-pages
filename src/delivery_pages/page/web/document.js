// What a document's page needs besides its HTML: an open contents list where there is room, and drawn diagrams.

import { h } from "./dom.js";

const PATIENCE = 15_000; // For one diagram.
// Diagrams are written in 16px, so on a phone their text never gets under 12px. Wider ones scroll.
const SMALLEST = innerWidth >= 900 ? 0.6 : 0.75;

const contents = document.querySelector(".toc");
if (contents) contents.open = innerWidth >= 900;

const diagrams = [...document.querySelectorAll("article pre.mermaid")].map((source) => ({ source, text: source.textContent, shown: source }));
const isDark = () => (document.documentElement.dataset.theme ?? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) === "dark";

let frame;
async function openFrame() {
  frame = h("iframe", { class: "drawing", src: document.querySelector("script[data-diagrams]").dataset.diagrams, sandbox: "allow-scripts", "aria-hidden": "true", tabindex: "-1" });
  const loaded = new Promise((resolve) => (frame.onload = resolve));
  document.body.append(frame);
  await loaded;
}

let asked = 0;
/** The frame's answer: a drawing, or what is wrong. One that never answers is replaced. */
async function drawn(text, dark) {
  if (!frame) await openFrame();
  const id = ++asked;
  return new Promise((resolve) => {
    const finish = (answer) => {
      clearTimeout(timer);
      removeEventListener("message", hear);
      resolve(answer);
    };
    const hear = ({ source, data }) => source === frame.contentWindow && data?.id === id && finish(data);
    const timer = setTimeout(() => {
      frame.remove();
      frame = null;
      finish({ wrong: "it takes too long" });
    }, PATIENCE);
    addEventListener("message", hear);
    frame.contentWindow.postMessage({ id, text, dark }, "*");
  });
}

/** The drawing as a picture, in which nothing can run. */
function picture(text, { svg, width }) {
  const src = URL.createObjectURL(new Blob([svg], { type: "image/svg+xml" }));
  const img = h("img", { src, alt: `Diagram: ${text.slice(0, 500)}`, onload: () => URL.revokeObjectURL(src) });
  img.style.width = `max(min(100%, ${width}px), ${width * SMALLEST}px)`;
  const room = h("div", { class: "tw diagram", tabindex: "0" }, img);
  const size = h("button", { type: "button", class: "btn", hidden: true });
  const say = () => (size.textContent = room.classList.contains("whole") ? "Make it readable" : "See the whole diagram");
  size.onclick = () => {
    room.classList.toggle("whole");
    say();
  };
  say();
  // Only one too wide for its place has two sizes.
  new ResizeObserver(() => (size.hidden = !room.classList.contains("whole") && room.scrollWidth <= room.clientWidth)).observe(room);
  return h("div", {}, size, room);
}

let round = 0;
async function drawAll() {
  const mine = ++round;
  const dark = isDark();
  for (const diagram of diagrams) {
    const answer = await drawn(diagram.text, dark);
    if (mine !== round) return; // The theme changed meanwhile.
    const element =
      typeof answer.svg === "string" && answer.width > 0
        ? picture(diagram.text, answer)
        : h("div", {}, h("p", { class: "note" }, `This diagram can't be drawn: ${String(answer.wrong).split("\n")[0]}`), diagram.source.cloneNode(true));
    diagram.shown.replaceWith(element);
    diagram.shown = element;
  }
}

if (diagrams.length) {
  // Whoever came for one part of the document stays at it while diagrams above it grow.
  let moved = false;
  for (const kind of ["wheel", "touchmove", "keydown", "pointerdown"]) addEventListener(kind, () => (moved = true), { once: true, passive: true });
  const goal = location.hash && document.getElementById(decodeURIComponent(location.hash.slice(1)));
  drawAll().then(() => goal && !moved && goal.scrollIntoView());
  new MutationObserver(drawAll).observe(document.documentElement, { attributeFilter: ["data-theme"] });
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", drawAll);
}
