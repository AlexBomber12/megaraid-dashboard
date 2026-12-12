(function () {
  const root = document.querySelector("#events-data[data-source]");
  const list = root.querySelector("#events-list");
  const more = root.querySelector("#events-load-more");
  const notice = root.querySelector("[data-new-events]");
  const empty = root.querySelector(".empty-state");
  const dashboard = root.dataset.source !== "controller";
  const firmware = root.dataset.source !== "dashboard";
  const params = new URLSearchParams(location.search);
  const severities = params.getAll("severity");
  const undatedOnly = params.get("undated") === "1";
  const undatedLink = root.querySelector("[data-undated-link]");
  const rows = new Map();
  const shown = new Set();
  const pending = new Set();
  const batch = 50;
  let older = dashboard ? root.dataset.olderUrl : null;
  let dashboardFloor = Infinity;
  let since = 0;
  let pollURL = new URL(root.dataset.pollUrl, location.href);
  let firmwareHead = null;
  let firmwareLoaded = false;
  let highestFirmwareRank = 0;
  let busy = false;

  function status(source, message) {
    const element = root.querySelector("[data-" + source + "-status]");
    element.textContent = message;
    element.hidden = !message;
  }

  function dashboardRow(node) {
    const id = Number(node.dataset.eventId);
    return { key: "d:" + id, time: Date.parse(node.querySelector("time").dateTime), id, node };
  }

  function span(className, value) {
    const node = document.createElement("span");
    node.className = className;
    node.textContent = value;
    return node;
  }

  function firmwareIdentity(event) {
    // UTC calibration can change without changing the source record.
    return JSON.stringify([event.time, event.code, event.level, event.category_label, event.description]);
  }

  function controllerRow(event, rank) {
    const node = document.createElement("li");
    node.className = "timeline__item events-timeline__item";
    node.classList.add(`events-timeline__item--${event.level}`);
    node.dataset.sequence = event.sequence;
    const body = document.createElement("div");
    body.className = "timeline__body";
    const meta = document.createElement("div");
    meta.className = "events-timeline__meta";
    const sequence = span("events-timeline__sequence", "#" + event.sequence);
    sequence.title = event.code;
    meta.append(root.querySelector('[data-event-level="' + event.level + '"]').content.cloneNode(true),
      span("events-timeline__category", event.category_label),
      root.querySelector("[data-controller-tag]").content.cloneNode(true), sequence);
    body.append(meta, span("timeline__message", event.description));
    const time = span("timeline__time", event.time + " · Controller time");
    if (event.occurred_at) {
      const stamp = document.createElement("time");
      stamp.dateTime = event.occurred_at;
      stamp.dataset.localTime = "";
      time.replaceChildren(stamp);
    }
    node.append(body, time);
    return { key: "c:" + event.sequence, time: event.occurred_at ? Date.parse(event.occurred_at) : -Infinity,
      id: rank, identity: firmwareIdentity(event), stamp: event.occurred_at, node };
  }

  function compare(a, b) {
    return b.time - a.time || a.key[0].localeCompare(b.key[0]) || b.id - a.id;
  }

  function available() {
    return Array.from(rows.values()).filter(r => !shown.has(r.key) && !pending.has(r.key)).sort(compare);
  }

  function controls() {
    more.hidden = !older && !available().length;
    more.disabled = busy;
    notice.hidden = !pending.size;
    notice.textContent = pending.size + (pending.size === 1 ? " new event" : " new events");
    empty.hidden = Boolean(shown.size || pending.size || busy ||
      root.querySelector('[role="status"]:not([hidden])'));
  }

  function insert(items) {
    const previous = Array.from(shown, key => rows.get(key)).sort(compare);
    let at = 0;
    for (const row of items.sort(compare)) {
      while (at < previous.length && compare(previous[at], row) <= 0) at++;
      list.insertBefore(row.node, previous[at]?.node || null);
      shown.add(row.key);
    }
    window.localTime.localizeAll(list);
  }

  async function response(url) {
    const result = await fetch(url, {cache: "no-store", credentials: "same-origin"});
    if (!result.ok || result.redirected) throw new Error("Read failed");
    return result;
  }

  async function fragment(url) {
    const result = await response(url);
    return new DOMParser().parseFromString(await result.text(), "text/html");
  }

  function add(row, isNew) {
    if (rows.has(row.key)) return;
    rows.set(row.key, row);
    if (isNew) pending.add(row.key);
  }

  async function pollDashboard() {
    let count;
    do {
      pollURL.searchParams.set("since", since);
      const doc = await fragment(pollURL);
      const nodes = doc.querySelectorAll("li[data-event-id]");
      count = nodes.length;
      for (const node of nodes) {
        const row = dashboardRow(node);
        add(row, true);
        since = Math.max(since, row.id);
      }
      const filters = doc.querySelector("#events-filters");
      if (filters) root.querySelector("#events-filters").replaceWith(filters);
      const next = doc.querySelector("#events-poller");
      if (next) pollURL.searchParams.set("filters_revision",
        new URL(next.getAttribute("hx-get"), location.href).searchParams.get("filters_revision"));
    } while (count === batch);
    status("dashboard", "");
  }

  async function pollFirmware(initial) {
    const allRecords = await (await response(root.dataset.controllerUrl)).json();
    // A successful empty read or reuse of a sequence for different content
    // starts a new log. Preserve Dashboard pagination and unpublished rows.
    const reset = !allRecords.length || allRecords.some(event => {
      const row = rows.get("c:" + event.sequence);
      return row && row.identity !== firmwareIdentity(event);
    });
    if (reset) {
      for (const [key, row] of rows) {
        if (!key.startsWith("c:")) continue;
        row.node.remove();
        rows.delete(key);
        shown.delete(key);
        pending.delete(key);
      }
      firmwareHead = null;
      highestFirmwareRank = 0;
    }
    const eligible = allRecords.filter(event =>
      event.level !== "debug" && (event.level !== "progress" || params.get("progress") === "1") &&
      (!severities.length || severities.includes(event.level)));
    const important = eligible.filter(event =>
      !event.occurred_at && ["critical", "warning"].includes(event.level));
    const records = undatedOnly ? important : eligible;
    undatedLink.hidden = undatedOnly || !important.length;
    undatedLink.textContent = important.length + " important controller events without a comparable time";
    let newer = firmwareLoaded && !initial;
    const common = records.findIndex(event => rows.has("c:" + event.sequence));
    const topRank = common < 0 ? highestFirmwareRank + records.length :
      rows.get("c:" + records[common].sequence).id + common;
    highestFirmwareRank = Math.max(highestFirmwareRank, topRank);
    let recalibrated = false;
    records.forEach((event, index) => {
      if (event.sequence === firmwareHead) newer = false;
      const key = "c:" + event.sequence;
      const existing = rows.get(key);
      if (!existing) {
        add(controllerRow(event, topRank - index), newer);
      } else if (existing.stamp !== event.occurred_at) {
        rows.set(key, controllerRow(event, existing.id));
        recalibrated = true;
      }
    });
    if (undatedOnly) {
      for (const event of eligible) {
        const key = "c:" + event.sequence;
        if (event.occurred_at && rows.delete(key)) {
          shown.delete(key);
          pending.delete(key);
          recalibrated = true;
        }
      }
    }
    if (recalibrated) {
      // Keep rows the reader already loaded and admit previously undated events
      // that now fall within that portion of the timeline.
      const visible = new Set(shown);
      Array.from(rows.values()).filter(row => !pending.has(row.key)).sort(compare)
        .slice(0, shown.size).forEach(row => visible.add(row.key));
      const anchor = Array.from(list.children).find(node => node.getBoundingClientRect().top >= 0);
      const key = anchor && (anchor.dataset.sequence ? "c:" + anchor.dataset.sequence : "d:" + anchor.dataset.eventId);
      const offset = anchor?.getBoundingClientRect().top;
      list.replaceChildren();
      shown.clear();
      insert(Array.from(visible, k => rows.get(k)));
      if (key && rows.has(key) && window.scrollY > 48) window.scrollBy(0, rows.get(key).node.getBoundingClientRect().top - offset);
    }
    if (!initial && !firmwareLoaded) {
      // Recovery of a previously unavailable source is a first page, not 1000 new events.
      const first = available().filter(row => row.key.startsWith("c:")).slice(0, batch);
      first.forEach(row => pending.add(row.key));
    }
    firmwareLoaded = true;
    if (records.length) firmwareHead = records[0].sequence;
    status("controller", "");
  }

  async function loadOlder() {
    let candidates = available();
    // Only the database is unbounded. Fetch until the next 50 entries are
    // known to precede every unseen database row (including timestamp ties).
    while (older && (candidates.length < batch || candidates[batch - 1].time <= dashboardFloor)) {
      const doc = await fragment(older);
      for (const node of doc.querySelectorAll("li[data-event-id]")) {
        const row = dashboardRow(node);
        add(row, false);
        dashboardFloor = Math.min(dashboardFloor, row.time);
      }
      older = doc.querySelector("#events-load-more")?.getAttribute("hx-get");
      candidates = available();
    }
    insert(candidates.slice(0, batch));
  }

  function publish() {
    insert(Array.from(pending, key => rows.get(key)));
    pending.clear();
    controls();
  }

  async function update(initial) {
    if (busy || (!initial && document.hidden)) return;
    busy = true;
    controls();
    await Promise.all([
      dashboard && !initial && pollDashboard().catch(() => status("dashboard", "Dashboard events unavailable. Retrying.")),
      firmware && pollFirmware(initial).catch(() => status("controller", "Controller log unavailable. Retrying.")),
    ]);
    if (initial) {
      list.replaceChildren();
      insert(available().slice(0, batch));
    }
    else if (window.scrollY < 48) publish();
    busy = false;
    controls();
  }

  for (const node of list.querySelectorAll("li[data-event-id]")) {
    const row = dashboardRow(node);
    add(row, false);
    since = Math.max(since, row.id);
    dashboardFloor = Math.min(dashboardFloor, row.time);
  }
  more.addEventListener("click", async () => {
    if (busy) return;
    busy = true;
    controls();
    try {
      await loadOlder();
      status("dashboard", "");
    } catch {
      status("dashboard", "Older Dashboard events unavailable. Try again.");
    } finally {
      busy = false;
      controls();
    }
  });
  notice.addEventListener("click", publish);
  document.querySelector("[data-live-refresh]").addEventListener("click", () => update(false));
  update(true);
  window.setInterval(() => update(false), 30000);
  document.addEventListener("visibilitychange", () => update(false));
})();
