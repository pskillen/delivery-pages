// What the testing screens share.

import { h } from "./dom.js";
import { passes } from "./sending.js";
import { items } from "./testing.js";
import { kept } from "./unsent.js";

/** From app.js and session.js: data(), load(), say(text), draw() for everything, and refresh() for the open screen. */
export const page = {};

export const LIST = "test/list";
export const toAsk = (item) => `test/${item.ask.id}/${item.q.id}`;
export const go = (to) => (location.hash = to);
export const route = () => location.hash.slice(1).split("/").map(decodeURIComponent);

/** The questions of the session, as they stand now. */
export const live = (also) => items(page.data(), { inSession: true, also });

/** Whether this reader can answer, now or as soon as something that passes has passed. */
export const may = ({ answering }) => answering.may || (kept().could && passes(answering.why_not));

export const heading = (...text) => h("h1", { tabindex: "-1" }, text);
export const button = (attributes, ...text) => h("button", { type: "button", ...attributes }, text);
