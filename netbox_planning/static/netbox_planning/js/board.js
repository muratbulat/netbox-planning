/*
 * netbox-planning kanban board (UI_UX_SPECIFICATION 4.4-4.6).
 *
 * Drag and drop (SortableJS, vendored) and the keyboard "Move to" menu both call the REST endpoint
 * POST /api/plugins/planning/tasks/{id}/move/ with {status, after | before} (the visible neighbours at the drop
 * position) and the card's ETag as If-Match. The server checks the permission, the board and the neighbours and
 * places the task (services.tasks.move); this script only reports. Any failure puts the card back where it was and
 * shows the server's reason (400), a permission message (403), "gone" (404) or a conflict (409/412; the affected
 * columns are reloaded). A successful move re-renders the card from the server.
 *
 * Quick-add posts the column's form and inserts the card the server renders. "Show more" appends the next page of
 * a column. Cards open the task drawer (drawer.js); ?task=<id> in the URL opens it on load and is shareable.
 *
 * All user-facing text comes from the server (#nbp-board-config, translated by Django). Without JavaScript the
 * board still renders, the card menus and quick-add post normal forms, and "Show more" links to the task list.
 */
(function () {
  "use strict";

  const config = JSON.parse(document.getElementById("nbp-board-config").textContent);
  const S = config.boardStrings;
  const messages = document.getElementById("nbp-board-messages");

  function fmt(template, values) {
    return template.replace(/\{(\w+)\}/g, (match, key) => (key in values ? values[key] : match));
  }

  function notify(text, level) {
    const div = document.createElement("div");
    div.className = `alert alert-${level || "info"} shadow-sm mb-2`;
    div.dataset.level = level || "info";
    div.dataset.testid = "kanban-message";
    div.textContent = text;
    messages.appendChild(div);
    setTimeout(() => div.remove(), level === "success" || level === "info" ? 6000 : 12000);
  }

  const urlFor = (template, pk) => template.replace(config.placeholder, String(pk));
  const containerFor = (statusId) => document.querySelector(`.nbp-column-cards[data-status="${statusId}"]`);
  const columnFor = (statusId) => document.querySelector(`.nbp-column[data-status="${statusId}"]`);
  const statusName = (statusId) => {
    const el = document.getElementById(`nbp-column-title-${statusId}`);
    return el ? el.textContent.trim() : "";
  };
  const cards = (container) => [...container.querySelectorAll(":scope > .nbp-card")];
  const returnUrl = () => {
    const params = new URLSearchParams(window.location.search);
    params.delete("task");
    const query = params.toString();
    return window.location.pathname + (query ? `?${query}` : "");
  };

  function refreshEmpty(statusId) {
    const column = columnFor(statusId);
    const container = containerFor(statusId);
    if (!column || !container) return;
    const empty = column.querySelector(".nbp-column-empty");
    if (empty) empty.hidden = cards(container).length > 0;
  }

  function changeCount(statusId, delta) {
    const badge = columnFor(statusId) && columnFor(statusId).querySelector(".nbp-column-count");
    if (!badge) return;
    const value = Math.max(0, Number(badge.dataset.count || 0) + delta);
    badge.dataset.count = String(value);
    badge.textContent = String(value);
  }

  async function jsonOf(response) {
    if (!(response.headers.get("Content-Type") || "").includes("application/json")) return null;
    try {
      return await response.json();
    } catch (err) {
      return null;
    }
  }

  function errorText(data) {
    if (!data || typeof data !== "object") return "";
    if (data.detail) return String(data.detail);
    return Object.values(data).flat().map(String).join(" ");
  }

  // ---------------------------------------------------------------- server-rendered fragments
  async function refreshCard(pk) {
    const old = document.querySelector(`.nbp-card[data-pk="${pk}"]`);
    if (!old) return null;
    const response = await fetch(`${urlFor(config.cardUrl, pk)}?return_url=${encodeURIComponent(returnUrl())}`, {
      credentials: "same-origin",
      headers: { Accept: "text/html" },
    });
    if (!response.ok || response.redirected) return old;
    return replaceCard(old, await response.text());
  }

  function replaceCard(old, html) {
    const holder = document.createElement("div");
    holder.innerHTML = html.trim(); // rendered and escaped by Django
    const card = holder.firstElementChild;
    if (!card) return old;
    old.replaceWith(card);
    return card;
  }

  async function reloadColumn(statusId) {
    const column = columnFor(statusId);
    const container = containerFor(statusId);
    if (!column || !container) return;
    const params = new URLSearchParams(config.filterQuery);
    params.set("offset", "0");
    const url = `${column.dataset.columnUrl}?${params}`;
    const response = await fetch(url, { credentials: "same-origin", headers: { Accept: "text/html" } });
    if (!response.ok || response.redirected) return;
    container.innerHTML = await response.text();
    refreshEmpty(statusId);
  }

  // ---------------------------------------------------------------- moving (drag and drop and the menu)
  function putBack(card, from, oldIndex) {
    card.remove();
    const siblings = cards(from);
    from.insertBefore(card, siblings[oldIndex] || null);
    refreshEmpty(from.dataset.status);
  }

  async function move(card, from, oldIndex, to, body) {
    const title = card.dataset.title;
    const pk = card.dataset.pk;
    const fromStatus = from.dataset.status;
    const toStatus = to.dataset.status;
    refreshEmpty(fromStatus);
    refreshEmpty(toStatus);
    let response;
    try {
      response = await fetch(urlFor(config.moveUrl, pk), {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
          "X-CSRFToken": config.csrfToken,
          "If-Match": card.dataset.etag,
        },
        body: JSON.stringify(body),
      });
    } catch (err) {
      putBack(card, from, oldIndex);
      notify(fmt(S.network, { title }), "danger");
      return null;
    }
    const data = await jsonOf(response);
    if (response.ok && data) {
      if (fromStatus !== toStatus) {
        changeCount(fromStatus, -1);
        changeCount(toStatus, +1);
      }
      card.dataset.etag = response.headers.get("ETag") || card.dataset.etag;
      const fresh = await refreshCard(pk);
      notify(fmt(fromStatus === toStatus ? S.reordered : S.moved, { title, status: statusName(toStatus) }), "success");
      return fresh;
    }
    putBack(card, from, oldIndex);
    if (!data) {
      notify(S.session, "danger");
    } else if (response.status === 409 || response.status === 412) {
      notify(fmt(S.conflict, { title }), "warning");
      await reloadColumn(fromStatus);
      if (toStatus !== fromStatus) await reloadColumn(toStatus);
    } else if (response.status === 403) {
      notify(fmt(S.forbidden, { title }), "danger");
    } else if (response.status === 404) {
      notify(fmt(S.gone, { title }), "danger");
      card.remove();
      changeCount(fromStatus, -1);
      refreshEmpty(fromStatus);
    } else {
      notify(fmt(S.invalid, { title, errors: errorText(data) || `HTTP ${response.status}` }), "danger");
    }
    return null;
  }

  function neighbours(card) {
    const previous = card.previousElementSibling;
    const next = card.nextElementSibling;
    const body = { status: Number(card.parentElement.dataset.status) };
    if (previous && previous.classList.contains("nbp-card")) body.after = Number(previous.dataset.pk);
    else if (next && next.classList.contains("nbp-card")) body.before = Number(next.dataset.pk);
    return body;
  }

  if (config.canMove && window.Sortable) {
    for (const container of document.querySelectorAll(".nbp-column-cards")) {
      window.Sortable.create(container, {
        group: "tasks",
        draggable: ".nbp-card",
        filter: ".nbp-locked, button, input, select, textarea, .dropdown-menu",
        preventOnFilter: false,
        animation: 150,
        delay: 150,
        delayOnTouchOnly: true,
        ghostClass: "nbp-ghost",
        chosenClass: "nbp-chosen",
        onStart: () => document.body.classList.add("nbp-dragging"),
        onEnd: (event) => {
          document.body.classList.remove("nbp-dragging");
          if (event.from === event.to && event.oldIndex === event.newIndex) return;
          move(event.item, event.from, event.oldIndex, event.to, neighbours(event.item));
        },
      });
    }
  }

  // Keyboard "Move to" menu: the same request, then the card keeps focus on its menu.
  document.addEventListener("submit", async (event) => {
    const form = event.target.closest(".nbp-move-form");
    if (!form) return;
    event.preventDefault();
    const submitter = event.submitter;
    const card = form.closest(".nbp-card");
    if (!submitter || !card) return;
    const from = card.parentElement;
    const oldIndex = cards(from).indexOf(card);
    let to = from;
    let body;
    if (submitter.dataset.move === "status") {
      to = containerFor(submitter.value);
      if (!to) return;
      const last = cards(to).pop();
      body = { status: Number(submitter.value) };
      if (last) body.after = Number(last.dataset.pk);
      to.appendChild(card);
    } else if (submitter.dataset.move === "up") {
      const previous = card.previousElementSibling;
      if (!previous) return;
      body = { status: Number(from.dataset.status), before: Number(previous.dataset.pk) };
      from.insertBefore(card, previous);
    } else {
      const next = card.nextElementSibling;
      if (!next) return;
      body = { status: Number(from.dataset.status), after: Number(next.dataset.pk) };
      from.insertBefore(card, next.nextElementSibling);
    }
    const fresh = await move(card, from, oldIndex, to, body);
    const target = fresh || card;
    const focusTarget = target.querySelector("[data-testid=kanban-card-menu]") || target.querySelector(".nbp-card-title");
    if (focusTarget) focusTarget.focus();
  });

  // ---------------------------------------------------------------- layout and display options
  const board = document.querySelector(".nbp-board");
  const row = document.querySelector(".nbp-columns");
  board.classList.add("nbp-js");

  // Desktop: the columns take the height left in the window, so each column scrolls its own cards and the headers
  // and quick-add stay in view. Small screens keep the natural page scroll.
  const wide = window.matchMedia("(min-width: 768px)");
  function fit() {
    if (!row) return;
    if (!wide.matches) {
      row.style.height = "";
      return;
    }
    const top = row.getBoundingClientRect().top + window.scrollY;
    row.style.height = `${Math.max(window.innerHeight - top - 16, 384)}px`;
  }
  fit();
  window.addEventListener("resize", fit);
  if (window.ResizeObserver) new ResizeObserver(fit).observe(document.getElementById("nbp-board-filters"));
  // NetBox's navigation on narrow screens opens above the content (a Bootstrap collapse): fit again after it moves.
  document.addEventListener("shown.bs.collapse", fit);
  document.addEventListener("hidden.bs.collapse", fit);

  // Display options are the viewer's NetBox user preferences (PATCH /api/users/config/, like NetBox's table
  // configuration); they apply at once and the server renders them on the next visit.
  function applyDisplay(key, value) {
    if (key === "hide_empty") {
      const anyFilled = document.querySelector(".nbp-column[data-status]:not(.nbp-column-vacant)") !== null;
      board.classList.toggle("nbp-hide-empty", Boolean(value) && anyFilled);
    } else if (key === "hide_closed") {
      board.classList.toggle("nbp-hide-closed", Boolean(value) && !config.closedOnly);
    } else if (key === "density") {
      board.classList.toggle("nbp-compact", value === "compact");
    }
  }

  async function saveDisplay(key, value) {
    if (!config.displayUrl) return;
    const data = config.displayPreference.split(".").reduceRight((inner, part) => ({ [part]: inner }), { [key]: value });
    try {
      const response = await fetch(config.displayUrl, {
        method: "PATCH",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", Accept: "application/json", "X-CSRFToken": config.csrfToken },
        body: JSON.stringify(data),
      });
      if (!response.ok) notify(S.displayFailed, "warning");
    } catch (err) {
      notify(S.displayFailed, "warning");
    }
  }

  for (const input of document.querySelectorAll("[data-display]")) {
    input.addEventListener("change", () => {
      const key = input.dataset.display;
      let value;
      if (key === "density") {
        if (!input.checked) return;
        value = input.value;
      } else {
        value = input.hasAttribute("data-invert") ? !input.checked : input.checked;
      }
      applyDisplay(key, value);
      saveDisplay(key, value);
    });
  }

  // ---------------------------------------------------------------- column management (toolbar ⋮ menu)
  // Opening the menu puts the cursor in "Add column"; one submission at a time (a normal POST and redirect).
  const more = document.getElementById("nbp-board-more");
  const columnName = document.getElementById("nbp-add-column-name");
  if (more && columnName) more.addEventListener("shown.bs.dropdown", () => columnName.focus());
  const columnForm = document.getElementById("nbp-add-column-form");
  if (columnForm) {
    columnForm.addEventListener("submit", (event) => {
      if (columnForm.dataset.busy) {
        event.preventDefault();
        return;
      }
      columnForm.dataset.busy = "1";
    });
  }

  // ---------------------------------------------------------------- quick-add
  // The column's "Add task" (footer) and "+" (header) open its title input; Enter adds, Escape cancels. Without
  // JavaScript the input is always visible and posts a normal form.
  const footerFor = (form) => form.parentElement.querySelector(".nbp-quick-add-footer");
  const openersFor = (statusId) => document.querySelectorAll(`.nbp-quick-add-open[data-status="${statusId}"]`);

  function openQuickAdd(statusId) {
    const form = document.getElementById(`nbp-quick-add-form-${statusId}`);
    if (!form) return;
    form.classList.add("nbp-open");
    const footer = footerFor(form);
    if (footer) footer.hidden = true;
    for (const opener of openersFor(statusId)) opener.setAttribute("aria-expanded", "true");
    const input = form.querySelector("input[name=title]");
    input.scrollIntoView({ block: "nearest" });
    input.focus();
  }

  function closeQuickAdd(form, restoreFocus) {
    const input = form.querySelector("input[name=title]");
    form.classList.remove("nbp-open");
    input.value = "";
    input.classList.remove("is-invalid");
    form.querySelector(".nbp-quick-add-error").textContent = "";
    const footer = footerFor(form);
    if (footer) footer.hidden = false;
    for (const opener of openersFor(form.dataset.status)) opener.setAttribute("aria-expanded", "false");
    if (restoreFocus && footer) footer.focus();
  }

  for (const button of document.querySelectorAll(".nbp-quick-add-open")) {
    button.addEventListener("click", () => openQuickAdd(button.dataset.status));
  }

  for (const form of document.querySelectorAll(".nbp-quick-add")) {
    const input = form.querySelector("input[name=title]");
    const error = form.querySelector(".nbp-quick-add-error");
    const statusId = form.dataset.status;
    let busy = false; // one request at a time: a second Enter while the first is pending does nothing
    input.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        event.preventDefault();
        closeQuickAdd(form, true);
      }
    });
    input.addEventListener("blur", () => {
      // Leaving an empty input closes it; typed text (or a shown error) stays until Escape or Enter.
      setTimeout(() => {
        if (!busy && !input.value.trim() && document.activeElement !== input) closeQuickAdd(form, false);
      }, 150);
    });
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const title = input.value.trim();
      if (!title || busy) return; // an empty title does nothing
      input.classList.remove("is-invalid");
      busy = true;
      input.readOnly = true;
      let response;
      try {
        response = await fetch(form.action, {
          method: "POST",
          credentials: "same-origin",
          headers: { Accept: "application/json", "X-CSRFToken": config.csrfToken },
          body: new FormData(form),
        });
      } catch (err) {
        error.textContent = fmt(S.addFailed, { errors: "" });
        input.classList.add("is-invalid");
        return;
      } finally {
        busy = false;
        input.readOnly = false;
      }
      const data = await jsonOf(response);
      if (response.status === 201 && data) {
        input.value = "";
        changeCount(statusId, +1);
        const column = columnFor(statusId);
        if (column && column.querySelector(".nbp-show-more")) {
          notify(fmt(S.addedEnd, { title: data.title, status: statusName(statusId) }), "success");
        } else {
          const holder = document.createElement("div");
          holder.innerHTML = data.card.trim();
          containerFor(statusId).appendChild(holder.firstElementChild);
          refreshEmpty(statusId);
          notify(fmt(S.added, { title: data.title, status: statusName(statusId) }), "success");
        }
        input.focus(); // ready for the next title
        return;
      }
      // Keep what was typed; show why it was refused.
      const reason = data ? Object.values(data.errors || {}).flat().join(" ") || data.message || "" : S.session;
      error.textContent = fmt(S.addFailed, { errors: reason });
      input.classList.add("is-invalid");
      input.focus();
    });
  }

  // ---------------------------------------------------------------- "Show more"
  document.addEventListener("click", async (event) => {
    const more = event.target.closest(".nbp-show-more");
    if (!more) return;
    event.preventDefault();
    const column = more.closest(".nbp-column");
    const container = column.querySelector(".nbp-column-cards");
    let response;
    try {
      response = await fetch(more.dataset.url, { credentials: "same-origin", headers: { Accept: "text/html" } });
    } catch (err) {
      notify(S.loadFailed, "danger");
      return;
    }
    if (!response.ok || response.redirected) {
      notify(S.loadFailed, "danger");
      return;
    }
    const holder = document.createElement("div");
    holder.innerHTML = await response.text();
    let first = null;
    for (const card of [...holder.children]) {
      if (document.querySelector(`.nbp-card[data-pk="${card.dataset.pk}"]`)) continue; // moved here meanwhile
      container.appendChild(card);
      if (!first) first = card;
    }
    if (response.headers.get("X-NBP-Has-More") === "1") {
      const url = new URL(more.dataset.url, window.location.origin);
      url.searchParams.set("offset", response.headers.get("X-NBP-Next-Offset"));
      more.dataset.url = url.pathname + url.search;
      // The label reads "Show more (N of M shown)": keep N current (number only, so every language works).
      const label = more.lastChild;
      label.textContent = label.textContent.replace(/\d+/, String(response.headers.get("X-NBP-Next-Offset")));
    } else {
      more.remove();
    }
    const firstTitle = first && first.querySelector(".nbp-card-title");
    if (firstTitle) firstTitle.focus();
  });

  // ---------------------------------------------------------------- the drawer
  function openDrawer(pk) {
    if (!window.nbpDrawer) return;
    window.nbpDrawer.open(pk, {
      returnUrl: returnUrl(),
      onOpen: (id) => {
        const params = new URLSearchParams(window.location.search);
        params.set("task", id);
        window.history.replaceState(null, "", `${window.location.pathname}?${params}`);
      },
      onClose: (id) => {
        const params = new URLSearchParams(window.location.search);
        params.delete("task");
        const query = params.toString();
        window.history.replaceState(null, "", window.location.pathname + (query ? `?${query}` : ""));
        const card = document.querySelector(`.nbp-card[data-pk="${id}"] .nbp-card-title`);
        if (card) card.focus();
      },
      onChange: (data) => {
        const card = document.querySelector(`.nbp-card[data-pk="${data.id}"]`);
        if (!card || !data.card) return;
        const from = card.parentElement.dataset.status;
        const to = String(data.status_id);
        const fresh = replaceCard(card, data.card);
        if (to && from !== to) {
          const target = containerFor(to);
          if (target) target.appendChild(fresh);
          else fresh.remove(); // its new column is hidden by a filter
          changeCount(from, -1);
          if (target) changeCount(to, +1);
          refreshEmpty(from);
          refreshEmpty(to);
        }
      },
    });
  }

  document.addEventListener("click", (event) => {
    const card = event.target.closest(".nbp-card");
    if (!card || event.defaultPrevented) return;
    const title = event.target.closest(".nbp-card-title");
    if (title && (event.ctrlKey || event.metaKey || event.shiftKey || event.button !== 0)) return; // new tab
    if (!title && event.target.closest("a, button, input, form, .dropdown-menu")) return;
    event.preventDefault();
    openDrawer(card.dataset.pk);
  });
  document.addEventListener("keydown", (event) => {
    const title = event.target.closest && event.target.closest(".nbp-card-title");
    if (title && event.key === " ") {
      event.preventDefault();
      openDrawer(title.closest(".nbp-card").dataset.pk);
    }
  });

  if (config.openTask && /^\d+$/.test(config.openTask)) openDrawer(config.openTask);
  window.nbpBoard = { reloadColumn, refreshCard }; // for diagnostics and browser tests
})();
