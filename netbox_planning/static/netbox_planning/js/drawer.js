/*
 * netbox-planning task drawer (UI_UX_SPECIFICATION 4.6), shared by the kanban board and the calendar.
 *
 * The drawer is a native modal <dialog>: the browser traps focus inside it, makes the page behind it inert and
 * fires "cancel" on Escape. Its content is server-rendered (tasks/<pk>/drawer/); every editable property is a
 * small form posting to tasks/<pk>/field/<group>/ with the task's ETag. The server validates, saves, and answers
 * with the re-rendered drawer (and the card), or with the drawer showing the user's input and the errors (400),
 * or the current values after a concurrent change (409). Nothing is validated or decided here.
 *
 * Unsaved changes: the title and the description are typed; closing the drawer while one of them differs from the
 * saved value asks first. Other properties save as soon as they change.
 *
 * All user-facing text comes from the server (#nbp-drawer-config, translated by Django).
 *
 * API: window.nbpDrawer.open(pk, {returnUrl, onChange(data), onOpen(pk), onClose(pk)}), .close(), .isOpen().
 */
(function () {
  "use strict";

  const configElement = document.getElementById("nbp-drawer-config");
  const dialog = document.getElementById("nbp-drawer");
  if (!configElement || !dialog) return;
  const config = JSON.parse(configElement.textContent);
  const S = config.strings;
  const body = document.getElementById("nbp-drawer-body");
  const confirmDialog = document.getElementById("nbp-drawer-confirm");
  document.getElementById("nbp-drawer-confirm-title").textContent = S.unsavedTitle;
  document.getElementById("nbp-drawer-confirm-body").textContent = S.unsavedBody;
  document.getElementById("nbp-drawer-confirm-keep").textContent = S.keepEditing;
  document.getElementById("nbp-drawer-confirm-discard").textContent = S.discard;

  let current = null; // {pk, opener, options}
  let lastFocus = null; // the last control focused inside the drawer (focus returns there after "Keep editing")
  let leaving = false; // a press on the backdrop: the title must not autosave on blur, closing asks first
  let saving = false; // one save at a time: a second request would carry a stale ETag and report a false conflict

  const urlFor = (template, pk, group) =>
    template.replace(config.placeholder, String(pk)).replace("FIELD", group || "");

  function fmt(template, values) {
    return template.replace(/\{(\w+)\}/g, (match, key) => (key in values ? values[key] : match));
  }

  function showMessage(text, level) {
    const inner = body.querySelector(".nbp-drawer-inner > .p-3") || body;
    const div = document.createElement("div");
    div.className = `alert alert-${level || "info"} py-2`;
    div.setAttribute("role", level === "success" ? "status" : "alert");
    div.dataset.testid = "drawer-message";
    div.textContent = text;
    inner.prepend(div);
    if (level === "success") setTimeout(() => div.remove(), 4000);
  }

  function setBusy(busy) {
    body.setAttribute("aria-busy", busy ? "true" : "false");
  }

  function placeholder(text) {
    const p = document.createElement("p");
    p.className = "p-3 text-secondary";
    p.textContent = text;
    body.replaceChildren(p);
  }

  // ---------------------------------------------------------------- loading
  async function load(pk) {
    setBusy(true);
    placeholder(S.loading);
    const params = new URLSearchParams();
    if (current && current.options.returnUrl) params.set("return_url", current.options.returnUrl);
    let response;
    try {
      response = await fetch(`${urlFor(config.drawerUrl, pk)}?${params}`, {
        credentials: "same-origin",
        headers: { Accept: "text/html" },
      });
    } catch (err) {
      placeholder(S.network);
      setBusy(false);
      return false;
    }
    setBusy(false);
    if (response.status === 404 || response.status === 403) {
      placeholder(S.gone);
      return false;
    }
    if (!response.ok || response.redirected) {
      placeholder(response.redirected ? S.session : S.loadFailed);
      return false;
    }
    render(await response.text());
    return true;
  }

  function render(html, focusId, group) {
    body.innerHTML = html; // server-rendered and escaped by Django
    wire();
    // Keep the focus where the user was; a button that has gone (Save description) hands it to the field it saved.
    let target = (focusId && document.getElementById(focusId)) || null;
    if (!target && group) {
      const form = body.querySelector(`.nbp-field-form[data-group="${group}"]`);
      target = form && !form.hidden ? form.querySelector("input:not([type=hidden]), select, textarea") : body.querySelector(".nbp-description-edit");
    }
    if (target) target.focus();
  }

  function focusHeading() {
    const heading = document.getElementById("nbp-drawer-title");
    if (heading) heading.focus();
  }

  // ---------------------------------------------------------------- open and close
  async function open(pk, options) {
    if (current && current.pk !== pk && dirty()) {
      if (!(await askDiscard())) return;
    }
    current = { pk, opener: current ? current.opener : document.activeElement, options: options || {} };
    if (!dialog.open) dialog.showModal();
    if (current.options.onOpen) current.options.onOpen(pk);
    if (await load(pk)) focusHeading();
    else {
      const close = document.createElement("button");
      close.type = "button";
      close.className = "btn btn-outline-secondary m-3";
      close.textContent = S.close;
      close.addEventListener("click", () => requestClose());
      body.appendChild(close);
      close.focus();
    }
  }

  function dirty() {
    for (const input of body.querySelectorAll("[data-initial]")) {
      if (input.value !== input.dataset.initial) return true;
    }
    return Boolean(body.querySelector(".nbp-field-form[data-dirty]"));
  }

  function askDiscard() {
    const before = lastFocus;
    return new Promise((resolve) => {
      confirmDialog.returnValue = "keep";
      const onClose = () => {
        // Chrome can deliver a late "close" from the previous answer after this dialog is shown again: only a
        // closed dialog has answered, so a close event while it is open is ignored.
        if (confirmDialog.open) return;
        confirmDialog.removeEventListener("close", onClose);
        const discard = confirmDialog.returnValue === "discard";
        // Keeping the edits puts the focus back where it was (the modal dialog would otherwise take it).
        if (!discard && before && body.contains(before)) before.focus();
        resolve(discard);
      };
      confirmDialog.addEventListener("close", onClose);
      confirmDialog.showModal();
      document.getElementById("nbp-drawer-confirm-keep").focus();
    });
  }

  async function requestClose() {
    if (dirty() && !(await askDiscard())) return;
    dialog.close();
  }

  dialog.addEventListener("cancel", (event) => {
    // Escape: ask first when something is unsaved.
    event.preventDefault();
    requestClose();
  });
  dialog.addEventListener("mousedown", (event) => {
    if (event.target !== dialog) return;
    leaving = true;
    setTimeout(() => {
      leaving = false;
    }, 500);
  });
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) requestClose(); // the backdrop
  });
  body.addEventListener("focusin", (event) => {
    lastFocus = event.target;
  });
  dialog.addEventListener("close", () => {
    if (!current) return;
    const { pk, opener, options } = current;
    current = null;
    body.replaceChildren();
    if (options.onClose) options.onClose(pk);
    if (opener && document.contains(opener) && typeof opener.focus === "function") opener.focus();
  });

  // ---------------------------------------------------------------- saving a property
  // A change made while another save is in flight (typing a title, then choosing a priority) is kept and sent
  // after it, into the freshly rendered form (the first save changes the ETag, so it cannot go out in parallel).
  let queued = null; // {group, entries}
  const SKIP = new Set(["etag", "csrfmiddlewaretoken"]);

  function save(form) {
    if (!current || !form.isConnected) return Promise.resolve();
    if (saving) {
      queued = { group: form.dataset.group, entries: [...new FormData(form).entries()].filter(([k]) => !SKIP.has(k)) };
      return Promise.resolve();
    }
    return send(form, null);
  }

  async function send(form, entries) {
    const group = form.dataset.group;
    const focusId = document.activeElement && body.contains(document.activeElement) ? document.activeElement.id : "";
    const payload = new FormData(form);
    if (entries) {
      for (const key of new Set([...payload.keys()].filter((k) => !SKIP.has(k)))) payload.delete(key);
      for (const [key, value] of entries) payload.append(key, value);
    }
    saving = true;
    setBusy(true);
    let response;
    let data = null;
    try {
      response = await fetch(form.action, {
        method: "POST",
        credentials: "same-origin",
        headers: { Accept: "application/json", "X-CSRFToken": config.csrfToken },
        body: payload,
      });
      if ((response.headers.get("Content-Type") || "").includes("application/json")) data = await response.json();
    } catch (err) {
      saving = false;
      queued = null;
      setBusy(false);
      showMessage(response ? S.session : S.network, "danger");
      return;
    }
    setBusy(false);
    if (!data) {
      saving = false;
      queued = null;
      showMessage(S.session, "danger");
      return;
    }
    // Still "saving" while the drawer is re-rendered: replacing the focused title input fires its blur, which must
    // not start a second save with the old ETag.
    if (data.drawer) render(data.drawer, focusId, group);
    saving = false;
    if (response.ok) {
      showMessage(S.saved, "success");
    } else if (response.status === 409) {
      showMessage(S.conflict, "warning");
    } else if (response.status === 403) {
      showMessage(data.message || S.forbidden, "danger");
    } else if (response.status === 404) {
      showMessage(S.gone, "danger");
    } else if (response.status === 400) {
      const invalid = body.querySelector(`.nbp-field-form[data-group="${group}"] .is-invalid, .nbp-field-form[data-group="${group}"] [aria-invalid="true"]`);
      const errors = Object.values(data.errors || {}).flat().join(" ");
      showMessage(fmt(S.saveFailed, { errors }), "danger");
      if (invalid) invalid.focus();
    }
    if (current && current.options.onChange && (response.ok || response.status === 409)) {
      current.options.onChange({ ...data, id: data.id || current.pk });
    }
    const next = queued;
    queued = null;
    if (next && response.ok && current) {
      const target = body.querySelector(`.nbp-field-form[data-group="${next.group}"]`);
      if (target) await send(target, next.entries);
    }
  }

  // ---------------------------------------------------------------- wiring the server-rendered content
  function wire() {
    for (const button of body.querySelectorAll("[data-nbp-drawer-close]")) {
      button.addEventListener("click", () => requestClose());
    }
    for (const form of body.querySelectorAll(".nbp-field-form")) {
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        save(form);
      });
      if (form.hasAttribute("data-autosave")) {
        form.addEventListener("change", () => save(form));
      } else {
        form.addEventListener("change", () => {
          form.dataset.dirty = "1";
        });
      }
    }
    const title = body.querySelector(".nbp-title-input");
    if (title) {
      title.addEventListener("keydown", (event) => {
        if (event.key === "Escape") {
          // Revert instead of closing the drawer.
          event.preventDefault();
          event.stopPropagation();
          title.value = title.dataset.initial;
        } else if (event.key === "Enter") {
          event.preventDefault();
          if (title.value.trim() && title.value !== title.dataset.initial) save(title.form);
          else title.value = title.dataset.initial;
        }
      });
      title.addEventListener("blur", (event) => {
        // Saving on blur, except when focus moves to the close controls (closing asks about unsaved changes).
        if (!title.isConnected || saving || leaving) return; // the drawer was re-rendered, closed or is saving
        const next = event.relatedTarget;
        if (next && next.closest && next.closest("[data-nbp-drawer-close]")) return;
        if (!title.value.trim()) title.value = title.dataset.initial;
        else if (title.value !== title.dataset.initial) save(title.form);
      });
    }
    const descriptionForm = body.querySelector("#nbp-drawer-description-form");
    const editButton = body.querySelector(".nbp-description-edit");
    const view = body.querySelector(".nbp-description-view");
    if (descriptionForm && editButton && view) {
      const textarea = descriptionForm.querySelector("textarea");
      editButton.addEventListener("click", () => {
        view.hidden = true;
        editButton.hidden = true;
        descriptionForm.hidden = false;
        textarea.focus();
      });
      descriptionForm.querySelector(".nbp-description-cancel").addEventListener("click", () => {
        textarea.value = textarea.dataset.initial;
        descriptionForm.hidden = true;
        view.hidden = false;
        editButton.hidden = false;
        editButton.focus();
      });
      textarea.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && textarea.value !== textarea.dataset.initial) {
          event.stopPropagation(); // let the dialog ask (cancel) instead of losing the text silently
        }
      });
    }
  }

  window.nbpDrawer = {
    open,
    close: requestClose,
    isOpen: () => dialog.open,
    current: () => (current ? current.pk : null),
  };
})();
