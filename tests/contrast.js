// Run inside the page. Returns the text in `boxes` inside `root` that stands out too little from what is behind it.
([root, boxes]) => {
  const LEAST = 4.5; // To 1, as WCAG asks of text this size.
  const canvas = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
  const rgba = (colour) => {
    canvas.clearRect(0, 0, 1, 1);
    canvas.fillStyle = colour;
    canvas.fillRect(0, 0, 1, 1);
    const [r, g, b, a] = canvas.getImageData(0, 0, 1, 1).data;
    return [[r, g, b], a / 255];
  };
  const over = (top, alpha, below) => top.map((c, n) => c * alpha + below[n] * (1 - alpha));
  const light = (colour) => {
    const [r, g, b] = colour.map((c) => (c / 255 <= 0.04045 ? c / 255 / 12.92 : ((c / 255 + 0.055) / 1.055) ** 2.4));
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const faint = [];
  const texts = document.createTreeWalker(document.querySelector(root), NodeFilter.SHOW_TEXT);
  while (texts.nextNode()) {
    const element = texts.currentNode.parentElement;
    if (!element.closest(boxes) || element.closest(".sr, :disabled")) continue;
    const around = [];
    for (let e = element; e; e = e.parentElement) around.unshift(getComputedStyle(e));
    let behind = [255, 255, 255];
    let opacity = 1;
    for (const style of around) {
      const [colour, alpha] = rgba(style.backgroundColor);
      opacity *= style.opacity;
      behind = over(colour, alpha * opacity, behind);
    }
    const [colour, alpha] = rgba(around.at(-1).color);
    const [a, b] = [light(over(colour, alpha * opacity, behind)), light(behind)].sort((x, y) => y - x);
    const ratio = (a + 0.05) / (b + 0.05);
    if (ratio < LEAST) faint.push(`"${texts.currentNode.data}" in ${element.closest(boxes).className}: ${ratio.toFixed(2)}`);
  }
  return faint;
};
