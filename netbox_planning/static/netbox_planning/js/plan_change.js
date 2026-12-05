/*
 * netbox-planning plan form: "Create a new task" modal (UI_UX 6.2). The modal is a Bootstrap modal (focus trap, Esc,
 * focus returns to the button). Submitting POSTs board, title and due date to the new-task endpoint; the created task
 * is added to the task selector and selected, and nothing else on the plan form is touched. Server text goes in with
 * textContent / Option(), never as HTML.
 */
(function () {
  "use strict";

  const modal = document.getElementById("nbp-new-task");
  const form = document.getElementById("nbp-new-task-form");
  const taskSelect = document.querySelector('select[name="task"]');
  const stringsElement = document.getElementById("nbp-new-task-strings");
  if (!modal || !form || !taskSelect || !stringsElement) return;
  const strings = JSON.parse(stringsElement.textContent);
  const errorBox = modal.querySelector(".nbp-new-task-errors");
  const submit = form.querySelector('button[type="submit"]');
  const status = document.querySelector(".nbp-new-task-status");

  function csrfToken() {
    const field = document.querySelector('input[name="csrfmiddlewaretoken"]');
    return field ? field.value : "";
  }

  function clearErrors() {
    errorBox.classList.add("d-none");
    errorBox.textContent = "";
    form.querySelectorAll("[data-error-for]").forEach((el) => {
      el.classList.add("d-none");
      el.textContent = "";
    });
    form.querySelectorAll("[aria-invalid]").forEach((el) => el.removeAttribute("aria-invalid"));
  }

  function showErrors(errors) {
    const general = [];
    Object.keys(errors || {}).forEach((name) => {
      const messages = errors[name] || [];
      const slot = form.querySelector(`[data-error-for="${name}"]`);
      const input = form.elements[name];
      if (slot && input) {
        slot.textContent = messages.join(" ");
        slot.classList.remove("d-none");
        input.setAttribute("aria-invalid", "true");
      } else {
        general.push(...messages);
      }
    });
    if (general.length) {
      errorBox.textContent = general.join(" ");
      errorBox.classList.remove("d-none");
    }
    const first = form.querySelector("[aria-invalid]");
    if (first) first.focus();
    else if (general.length) errorBox.focus();
  }

  function selectTask(task) {
    const instance = taskSelect.tomselect;
    if (instance) {
      const valueField = instance.settings.valueField || "id";
      const labelField = instance.settings.labelField || "display";
      instance.addOption({ [valueField]: String(task.id), [labelField]: task.display });
      instance.setValue(String(task.id));
    } else {
      taskSelect.appendChild(new Option(task.display, String(task.id), true, true));
      taskSelect.dispatchEvent(new Event("change", { bubbles: true }));
    }
  }

  modal.addEventListener("shown.bs.modal", () => {
    const field = form.elements.board.value ? form.elements.title : form.elements.board;
    field.focus();
  });
  modal.addEventListener("hidden.bs.modal", () => {
    clearErrors();
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    clearErrors();
    submit.disabled = true;
    errorBox.setAttribute("tabindex", "-1");
    try {
      const response = await fetch(modal.dataset.url, {
        method: "POST",
        credentials: "same-origin",
        headers: { "X-CSRFToken": csrfToken(), Accept: "application/json" },
        body: new FormData(form),
      });
      let data = null;
      try {
        data = await response.json();
      } catch (e) {
        showErrors({ __all__: [strings.session] });
        return;
      }
      if (response.status === 201) {
        selectTask(data);
        form.reset();
        if (status) status.textContent = strings.created.replace("{title}", data.display);
        const close = modal.querySelector('[data-bs-dismiss="modal"]');
        if (close) close.click();
        return;
      }
      showErrors(data.errors || { __all__: [response.status === 403 ? strings.forbidden : strings.failed] });
    } catch (e) {
      showErrors({ __all__: [strings.network] });
    } finally {
      submit.disabled = false;
    }
  });
})();
