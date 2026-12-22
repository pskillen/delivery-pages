// Builds elements. Text only ever becomes a text node, so nothing in a record can turn into markup.

/** h("a", {class: "x", href: "y", onclick: f}, "text", child, …). Children that are null, false or "" are left out. */
export function h(tag, attributes, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes ?? {})) {
    if (value == null || value === false) continue;
    if (typeof value === "function") element[name] = value;
    else element.setAttribute(name, value === true ? "" : value);
  }
  element.append(...children.flat(Infinity).filter((child) => child != null && child !== false && child !== ""));
  return element;
}

const HANDLERS = ["onclick", "onchange", "oninput", "onsubmit"];

/**
 * Makes what is in `old` like what is in `fresh`, keeping the elements that are there. So the focus, what is being typed
 * and a tap under way survive. Handlers must find their elements by the event, because those they were made with may go.
 */
export function patch(old, fresh) {
  let at = old.firstChild;
  const removeUntil = (end) => {
    while (at !== end) {
      const gone = at;
      at = at.nextSibling;
      gone.remove();
    }
  };
  for (const node of [...fresh.childNodes]) {
    const key = node.dataset?.key;
    const same = key ? [...old.children].find((e) => e.dataset.key === key) : at && !at.dataset?.key && at;
    if (!same || same.nodeName !== node.nodeName) {
      old.insertBefore(node, at);
      continue;
    }
    removeUntil(same);
    at = same.nextSibling;
    if (same.nodeType !== Node.TEXT_NODE) sync(same, node);
    else if (same.data !== node.data) same.data = node.data;
  }
  removeUntil(null);
}

function sync(old, fresh) {
  // The page's policy allows styles to be set, but not as an attribute.
  for (const { name } of [...old.attributes]) if (name !== "style" && !fresh.hasAttribute(name)) old.removeAttribute(name);
  for (const { name, value } of fresh.attributes) if (name !== "style" && old.getAttribute(name) !== value) old.setAttribute(name, value);
  if (old.style.cssText !== fresh.style.cssText) old.style.cssText = fresh.style.cssText;
  for (const name of HANDLERS) old[name] = fresh[name];
  if (!old.matches("input, textarea")) patch(old, fresh);
  else if (old !== document.activeElement && old.value !== fresh.value) old.value = fresh.value;
}

export const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

const day = (at) => `${at.getDate()} ${MONTHS[at.getMonth()]}`;
const clock = (at) => `${String(at.getHours()).padStart(2, "0")}:${String(at.getMinutes()).padStart(2, "0")}`;

export function when(text) {
  const at = new Date(text);
  const year = at.getFullYear() === new Date().getFullYear() ? "" : ` ${at.getFullYear()}`;
  return `${day(at)}${year}, ${clock(at)}`;
}

/** The time today, or the day before that. */
export function shortWhen(text) {
  const at = new Date(text);
  return at.toDateString() === new Date().toDateString() ? clock(at) : day(at);
}
