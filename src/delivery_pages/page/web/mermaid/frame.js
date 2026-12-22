// Runs in a sealed frame beside a document. It is sent a diagram's text and answers with a drawing, or with what is wrong.
// Mermaid needs inline styles, which the page itself doesn't allow, and nothing here can reach the page or the network.

let last = Promise.resolve();

addEventListener("message", ({ source, data }) => {
  last = last.then(async () => {
    try {
      source.postMessage({ id: data.id, ...(await draw(data)) }, "*");
    } catch (error) {
      source.postMessage({ id: data.id, wrong: String(error?.message ?? error) }, "*");
    }
  });
});

async function draw({ id, text, dark }) {
  mermaid.initialize({
    startOnLoad: false,
    securityLevel: "strict",
    theme: dark ? "dark" : "default",
    fontFamily: "system-ui, sans-serif",
    htmlLabels: false, // Plain SVG text shows in a picture in every browser.
    suppressErrorRendering: true,
  });
  const { svg } = await mermaid.render(`diagram-${id}`, text);
  document.body.replaceChildren();
  const drawing = new DOMParser().parseFromString(svg, "text/html").querySelector("svg");
  const { width, height } = drawing.viewBox.baseVal;
  drawing.setAttribute("width", width);
  drawing.setAttribute("height", height);
  drawing.style.maxWidth = "";
  return { svg: new XMLSerializer().serializeToString(drawing), width, height };
}
