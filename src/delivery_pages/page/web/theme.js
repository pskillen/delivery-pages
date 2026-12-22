// Runs before the page is drawn, so that a chosen theme doesn't flash. Without a choice the device's own setting holds.
const KEY = "delivery-pages.theme";
const root = document.documentElement;

try {
  const chosen = localStorage.getItem(KEY);
  if (chosen === "light" || chosen === "dark") root.dataset.theme = chosen;
} catch {} // No storage: the choice lasts until the page is closed.

addEventListener("click", (event) => {
  if (!event.target.closest?.("button#theme")) return;
  const now = root.dataset.theme ?? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  root.dataset.theme = now === "dark" ? "light" : "dark";
  try {
    localStorage.setItem(KEY, root.dataset.theme);
  } catch {}
});
