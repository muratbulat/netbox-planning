/*
 * netbox-planning My work page: task titles open the task drawer (drawer.js); a modified click (new tab) still
 * opens the task's page, which is also what happens without JavaScript. ?task=<pk> opens the drawer on load.
 * A change made in the drawer can move the task to another bucket (or close it), so the page reloads when the
 * drawer closes after a change.
 */
(function () {
  "use strict";

  const configElement = document.getElementById("nbp-my-work-config");
  if (!configElement || !window.nbpDrawer) return;
  const config = JSON.parse(configElement.textContent);
  let changed = false;

  function withoutTask() {
    const params = new URLSearchParams(window.location.search);
    params.delete("task");
    const query = params.toString();
    return window.location.pathname + (query ? `?${query}` : "");
  }

  function openTask(pk) {
    changed = false;
    window.nbpDrawer.open(String(pk), {
      returnUrl: withoutTask(),
      onOpen: (id) => {
        const params = new URLSearchParams(window.location.search);
        params.set("task", id);
        window.history.replaceState(null, "", `${window.location.pathname}?${params}`);
      },
      onChange: () => {
        changed = true;
      },
      // drawer.js returns the focus to the title that opened it.
      onClose: () => {
        const url = withoutTask();
        window.history.replaceState(null, "", url);
        if (changed) window.location.assign(url);
      },
    });
  }

  document.addEventListener("click", (event) => {
    const link = event.target.closest(".nbp-my-work-title[data-nbp-open]");
    if (!link) return;
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button) return;
    event.preventDefault();
    openTask(link.dataset.nbpOpen);
  });

  if (/^\d+$/.test(config.openTask || "")) openTask(config.openTask);
})();
