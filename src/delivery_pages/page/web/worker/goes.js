// Given out in place of keeps.js when there is nothing to keep. It takes away the stored page, and then itself.

addEventListener("install", () => skipWaiting());

addEventListener("activate", (event) => {
  event.waitUntil(Promise.all([caches.delete(`delivery-pages ${new URL(registration.scope).pathname}`), registration.unregister()]));
});
