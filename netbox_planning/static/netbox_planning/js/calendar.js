/*
 * netbox-planning calendar (UI_UX_SPECIFICATION.md section 7).
 *
 * All data, permissions and user-facing strings come from the server: the page's JSON config
 * (#nbp-calendar-config, localised by Django) and the calendar REST endpoint. No hard-coded
 * user-facing text lives in this file.
 *
 * Time zones: task dates and times are wall-clock values. The server sends them without an
 * offset and FullCalendar runs in "UTC" mode, so they are displayed exactly as entered, with no
 * daylight-saving shifts. "Now" is the server's wall-clock time in the user's calendar time zone.
 *
 * Maintenance windows and outages are read-only here (edited on their own page). Schedule warnings
 * are calculated by the server (services/conflicts.py) and arrive with the events; this file only
 * displays their localized messages.
 *
 * Rescheduling uses the normal REST endpoints (PATCH tasks/{id}/, milestones/{id}/) with an
 * If-Match header carrying the event's ETag: NetBox checks it under a row lock and answers 412
 * if the record changed since the calendar loaded it. Every failure reverts the event.
 */
(function () {
  "use strict";

  const config = JSON.parse(document.getElementById("nbp-calendar-config").textContent);
  const S = config.strings;
  const DAY = 86400000;
  // Localised by FullCalendar (config.locale); UTC mode keeps the wall-clock values.
  const DATE_FORMAT = { year: "numeric", month: "short", day: "numeric", timeZone: "UTC", locale: config.locale };
  const DATETIME_FORMAT = { ...DATE_FORMAT, hour: "2-digit", minute: "2-digit" };

  function fmt(template, values) {
    return template.replace(/\{(\w+)\}/g, (match, key) => (key in values ? values[key] : match));
  }

  // ---------------------------------------------------------------- messages
  const messages = document.getElementById("nbp-calendar-messages");
  function notify(text, level) {
    const div = document.createElement("div");
    div.className = `alert alert-${level || "info"} shadow-sm mb-2`;
    div.setAttribute("data-level", level || "info");
    div.textContent = text;
    messages.appendChild(div);
    setTimeout(() => div.remove(), level === "success" || level === "info" ? 6000 : 12000);
  }

  // ---------------------------------------------------------------- confirmation dialog
  const dialog = document.getElementById("nbp-calendar-confirm");
  document.getElementById("nbp-calendar-confirm-title").textContent = S.confirmTitle;
  document.getElementById("nbp-calendar-confirm-ok").textContent = S.confirmOk;
  document.getElementById("nbp-calendar-confirm-cancel").textContent = S.confirmCancel;
  function confirmChange(text) {
    return new Promise((resolve) => {
      document.getElementById("nbp-calendar-confirm-body").textContent = text;
      dialog.returnValue = "cancel";
      dialog.addEventListener("close", () => resolve(dialog.returnValue === "ok"), { once: true });
      dialog.showModal();
      document.getElementById("nbp-calendar-confirm-ok").focus();
    });
  }

  // ---------------------------------------------------------------- date helpers (UTC mode = wall clock)
  const pad = (n) => String(n).padStart(2, "0");
  const isoDate = (d) => `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())}`;
  const isoTime = (d) => `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:${pad(d.getUTCSeconds())}`;
  const addDays = (dateStr, days) => isoDate(new Date(Date.parse(`${dateStr}T00:00:00Z`) + days * DAY));
  const dayDiff = (a, b) => Math.round((Date.UTC(a.getUTCFullYear(), a.getUTCMonth(), a.getUTCDate()) -
    Date.UTC(b.getUTCFullYear(), b.getUTCMonth(), b.getUTCDate())) / DAY);

  /*
   * New field values for a dropped or resized event. Rules (also documented in the API spec):
   * - all-day task moved: start and due date shift by the same number of days, times unchanged;
   * - timed task moved: the moved endpoints take the new date and time;
   * - resize: only the due date (and due time for timed tasks) changes; all-day ends are exclusive;
   * - milestone moved: due date.
   */
  function patchFor(event, oldEvent, resized) {
    const p = event.extendedProps;
    if (p.kind === "milestone") {
      return { due_date: isoDate(event.start) };
    }
    if (event.allDay) {
      if (resized) {
        return { due_date: addDays(isoDate(event.end), -1) };
      }
      const shift = dayDiff(event.start, oldEvent.start);
      const body = {};
      if (p.start_date) body.start_date = addDays(p.start_date, shift);
      if (p.due_date) body.due_date = addDays(p.due_date, shift);
      return body;
    }
    if (resized) {
      return { due_date: isoDate(event.end), due_time: isoTime(event.end) };
    }
    const body = {};
    if (p.start_date && p.due_date && event.end) {
      body.start_date = isoDate(event.start);
      body.start_time = isoTime(event.start);
      body.due_date = isoDate(event.end);
      body.due_time = isoTime(event.end);
    } else if (p.start_date && p.start_time) {
      body.start_date = isoDate(event.start);
      body.start_time = isoTime(event.start);
      if (p.due_date) body.due_date = addDays(p.due_date, dayDiff(event.start, oldEvent.start));
    } else {
      body.due_date = isoDate(event.start);
      body.due_time = isoTime(event.start);
      if (p.start_date) body.start_date = addDays(p.start_date, dayDiff(event.start, oldEvent.start));
    }
    return body;
  }

  function describe(body) {
    const parts = [];
    const fmtDate = (d, t) => calendar.formatDate(t ? `${d}T${t}` : d, t ? DATETIME_FORMAT : DATE_FORMAT);
    const start = body.start_date;
    const due = body.due_date;
    if (start && due && start !== due) {
      parts.push(`${fmtDate(start, body.start_time)} – ${fmtDate(due, body.due_time)}`);
    } else if (due || start) {
      parts.push(fmtDate(due || start, body.due_time || body.start_time));
    }
    return parts.join("");
  }

  function errorText(data) {
    if (!data || typeof data !== "object") return "";
    return Object.values(data).flat().map(String).join(" ");
  }

  async function reschedule(info, resized) {
    const event = info.event;
    const title = event.title;
    if (!event.extendedProps.editable) {
      info.revert();
      notify(S.readOnly, "warning");
      return;
    }
    if (!resized && info.oldEvent.allDay !== event.allDay) {
      info.revert();
      notify(S.allDaySwitch, "warning");
      return;
    }
    const body = patchFor(event, info.oldEvent, resized);
    const when = describe(body);
    if (!(await confirmChange(fmt(S.confirmBody, { title, when })))) {
      info.revert();
      notify(S.cancelled, "info");
      return;
    }
    let response;
    try {
      response = await fetch(event.extendedProps.api_url, {
        method: "PATCH",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
          "X-CSRFToken": config.csrfToken,
          "If-Match": event.extendedProps.etag,
        },
        body: JSON.stringify(body),
      });
    } catch (err) {
      info.revert();
      notify(S.network, "danger");
      return;
    }
    if (response.ok) {
      notify(fmt(S.saved, { title, when }), "success");
      calendar.refetchEvents();
      return;
    }
    info.revert();
    let data = null;
    try {
      data = await response.json();
    } catch (err) {
      data = null;
    }
    if (response.status === 412) {
      notify(fmt(S.conflict, { title }), "warning");
    } else if (response.status === 403) {
      notify(fmt(S.forbidden, { title }), "danger");
    } else if (response.status === 404) {
      notify(fmt(S.gone, { title }), "danger");
    } else if (response.status === 400) {
      notify(fmt(S.invalid, { title, errors: errorText(data) }), "danger");
    } else {
      notify(fmt(S.invalid, { title, errors: `HTTP ${response.status}` }), "danger");
    }
    calendar.refetchEvents();
  }

  // ---------------------------------------------------------------- time-grid height and initial scroll
  // FullCalendar ignores view-specific heights, and scrollTime has no effect on an auto-height grid.
  const SCROLL_TIME = "07:00:00";
  const TIME_GRID_HEIGHT = 640;
  const heightFor = (type) => (type.startsWith("timeGrid") ? TIME_GRID_HEIGHT : "auto");
  function fitHeight(view) {
    const wanted = heightFor(view.type);
    if (calendar.getOption("contentHeight") === wanted) return;
    calendar.setOption("contentHeight", wanted);
    if (wanted !== "auto") calendar.scrollToTime(SCROLL_TIME);
  }

  // ---------------------------------------------------------------- URL state and filters
  const pageParams = new URLSearchParams(window.location.search);
  function syncUrl(view) {
    const params = new URLSearchParams(window.location.search);
    params.set("view", view.type);
    params.set("date", isoDate(view.currentStart));
    window.history.replaceState(null, "", `${window.location.pathname}?${params}`);
    document.getElementById("nbp-calendar-view-input").value = view.type;
    document.getElementById("nbp-calendar-date-input").value = isoDate(view.currentStart);
  }

  function eventsSource(fetchInfo, success, failure) {
    const params = new URLSearchParams({
      start: fetchInfo.startStr.slice(0, 10),
      end: fetchInfo.endStr.slice(0, 10),
      format: "fullcalendar",
    });
    for (const name of config.filterParams) {
      for (const value of pageParams.getAll(name)) params.append(name, value);
    }
    fetch(`${config.eventsUrl}?${params}`, { credentials: "same-origin", headers: { Accept: "application/json" } })
      .then((r) => (r.ok ? r.json() : Promise.reject(r)))
      .then((events) => {
        const count = (kind) => events.filter((e) => e.extendedProps.kind === kind).length;
        const warned = events.filter((e) => (e.extendedProps.warnings || []).length);
        document.getElementById("nbp-calendar-counts").textContent = fmt(S.counts, {
          tasks: count("task"),
          milestones: count("milestone"),
          changes: count("change"),
          maintenance: count("maintenance"),
          warnings: warned.reduce((n, e) => n + e.extendedProps.warnings.length, 0),
        });
        showWarnings(warned);
        success(events);
      })
      .catch((err) => {
        notify(S.loadFailed, "danger");
        failure(err);
      });
  }

  // ---------------------------------------------------------------- schedule warnings (server-calculated)
  const warningsBox = document.getElementById("nbp-calendar-warnings");
  function showWarnings(events) {
    const list = warningsBox.querySelector("ul");
    list.replaceChildren();
    for (const event of events) {
      for (const warning of event.extendedProps.warnings) {
        const li = document.createElement("li");
        li.className = "list-group-item";
        li.dataset.code = warning.code;
        li.dataset.window = event.extendedProps.id;
        const link = document.createElement("a");
        link.href = event.url;
        link.textContent = event.title;
        const icon = document.createElement("i");
        icon.className = "mdi mdi-alert text-warning me-1";
        icon.setAttribute("aria-hidden", "true");
        li.append(icon, link, document.createTextNode(`: ${warning.message}`));
        list.appendChild(li);
      }
    }
    warningsBox.hidden = list.children.length === 0;
  }

  function windowTooltip(p) {
    const parts = [p.kind_label, p.status_label];
    if (p.provider_name) parts.push(p.provider_name);
    if (p.change_freeze) parts.push(S.changeFreeze);
    return [parts.join(" · "), ...(p.warnings || []).map((w) => `⚠ ${w.message}`)].join("\n");
  }

  function decorate(el, p) {
    if (p.kind !== "maintenance" && p.kind !== "change") return;
    const icons = p.kind === "change" ? ["mdi-clock-outline"] : [p.window_kind === "outage" ? "mdi-flash" : "mdi-wrench"];
    if (p.change_freeze) icons.push("mdi-snowflake");
    if ((p.warnings || []).length) icons.push("mdi-alert");
    const title = el.querySelector(".fc-event-title, .fc-list-event-title a");
    if (!title) return;
    for (const name of icons.reverse()) {
      const i = document.createElement("i");
      i.className = `mdi ${name} nbp-event-icon`;
      i.setAttribute("aria-hidden", "true");
      title.prepend(i);
    }
  }

  // ---------------------------------------------------------------- add task with the selected day
  const addButton = document.getElementById("nbp-calendar-add");
  function selectDay(dateStr) {
    if (!addButton || !config.addTaskUrl) return;
    const back = `${window.location.pathname}${window.location.search}`;
    addButton.href = `${config.addTaskUrl}?due_date=${dateStr}&return_url=${encodeURIComponent(back)}`;
    addButton.querySelector("span").textContent = fmt(S.addTaskOn, {
      date: calendar.formatDate(dateStr, DATE_FORMAT),
    });
    addButton.dataset.date = dateStr;
  }

  // Milestones use the record's colour (or the calendar's default) as an opaque background: black or white text, whichever reads better (4.5:1).
  function readableText(el) {
    const m = /rgba?\((\d+),\s*(\d+),\s*(\d+)/.exec(window.getComputedStyle(el).backgroundColor);
    if (!m) return;
    const [r, g, b] = [m[1], m[2], m[3]].map((n) => {
      const v = Number(n) / 255;
      return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
    });
    const color = 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.179 ? "#000" : "#fff";
    el.style.setProperty("--nbp-event-fg", color);
  }

  // ---------------------------------------------------------------- calendar
  const nowOffset = Date.parse(`${config.now}Z`) - Date.now();
  const calendar = new FullCalendar.Calendar(document.getElementById("nbp-calendar"), {
    locale: config.locale,
    timeZone: "UTC",
    now: () => new Date(Date.now() + nowOffset),
    initialView: config.initialView,
    initialDate: config.initialDate || undefined,
    firstDay: 1,
    weekNumbers: true,
    weekNumberCalculation: "ISO",
    nowIndicator: true,
    navLinks: true,
    dayMaxEvents: true,
    // Week and day views scroll inside a fixed-height grid (fitHeight) so the working day (07:00) is shown
    // first while all 24 hours stay reachable; month and agenda grow with their content.
    scrollTime: SCROLL_TIME,
    scrollTimeReset: false,
    contentHeight: heightFor(config.initialView),
    editable: false,
    eventResizableFromStart: false,
    headerToolbar: { left: "prev,next today", center: "title", right: "dayGridMonth,timeGridWeek,timeGridDay,listWeek" },
    buttonText: { list: S.agenda },
    events: eventsSource,
    datesSet: (info) => {
      fitHeight(info.view);
      syncUrl(info.view);
    },
    dateClick: (info) => selectDay(isoDate(info.date)),
    // Tasks open in the task drawer (drawer.js); a modified click still opens the task's page, which stays the
    // accessible alternative. Milestones and maintenance windows open their pages.
    eventClick: (info) => {
      const p = info.event.extendedProps;
      const modified = info.jsEvent.ctrlKey || info.jsEvent.metaKey || info.jsEvent.shiftKey || info.jsEvent.button;
      if (p.kind !== "task" || modified || !window.nbpDrawer) return;
      info.jsEvent.preventDefault();
      openTask(p.id);
    },
    eventDrop: (info) => reschedule(info, false),
    eventResize: (info) => reschedule(info, true),
    eventDidMount: (info) => {
      const p = info.event.extendedProps;
      if (p.kind === "maintenance") {
        info.el.setAttribute("title", windowTooltip(p));
        info.el.dataset.warnings = String((p.warnings || []).length);
      } else if (p.kind === "change") {
        info.el.setAttribute("title", [p.kind_label, p.state_label].join(" · "));
      } else {
        // A board or status the viewer may not view comes as null and is left out.
        const parts = p.kind === "task" ? [p.board_name, p.status_name] : [p.board_name];
        if (!p.editable) parts.push(S.readOnly);
        info.el.setAttribute("title", parts.filter(Boolean).join(" · "));
      }
      decorate(info.el, p);
      if (info.el.classList.contains("nbp-milestone")) readableText(info.el);
      info.el.dataset.kind = p.kind;
      info.el.dataset.pk = p.id;
      info.el.dataset.editable = p.editable ? "true" : "false";
    },
  });
  calendar.render();
  window.nbpCalendar = calendar; // for diagnostics and browser tests

  // ---------------------------------------------------------------- task drawer (M3)
  function openTask(id) {
    const back = new URLSearchParams(window.location.search);
    back.delete("task");
    window.nbpDrawer.open(String(id), {
      returnUrl: `${window.location.pathname}?${back}`,
      // Dates and statuses changed in the drawer show up at once.
      onChange: () => calendar.refetchEvents(),
      // A ?task= deep link must not reopen the drawer after it was closed and the page is reloaded.
      onClose: () => {
        const params = new URLSearchParams(window.location.search);
        if (!params.has("task")) return;
        params.delete("task");
        const query = params.toString();
        window.history.replaceState(null, "", `${window.location.pathname}${query ? `?${query}` : ""}`);
      },
    });
  }
  if (config.openTask && /^\d+$/.test(config.openTask) && window.nbpDrawer) openTask(config.openTask);
})();
