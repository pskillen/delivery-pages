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
