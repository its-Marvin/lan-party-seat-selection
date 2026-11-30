"use strict";

/* /admin/audit: the audit log, newest first, with filters and older entries on demand.
 * The server decides which entries are security-relevant (security.is_security_relevant). */

const PAGE_SIZE = 200;

let nextBefore = null;   // cursor for "Load older entries" (null: nothing older)
let shown = 0;
let generation = 0;      // a newer load makes the answers of older ones stale

function filterParams() {
  const f = $("audit-filter");
  const params = new URLSearchParams({ limit: String(PAGE_SIZE) });
  const q = f.q.value.trim();
  if (q) params.set("q", q);
  if (f.action.value) params.set("action", f.action.value);
  if (f.security.checked) params.set("security", "1");
  return params;
}

function filtered() {
  const f = $("audit-filter");
  return Boolean(f.q.value.trim() || f.action.value || f.security.checked);
}

function describeDetails(details) {
  return Object.entries(details).map(([key, value]) => {
    if (Array.isArray(value) && value.length === 2) return `${key}: ${JSON.stringify(value[0])} → ${JSON.stringify(value[1])}`;
    if (value && typeof value === "object") return `${key}: ${JSON.stringify(value)}`;
    return `${key}: ${value}`;
  }).join(" · ");
}

function entryRow(e) {
  return el("tr", {},
    el("td", { class: "nowrap" }, e.ts + " UTC"),
    el("td", {}, e.actor),
    el("td", { class: e.security ? "action-security" : "" }, e.action),
    el("td", { class: "details" }, describeDetails(e.details)),
  );
}

/** Phone layout: each cell shows its column name (table.stack). */
function labelCells(tbody) {
  const heads = Array.from(tbody.closest("table").querySelectorAll("thead th"), (th) => th.textContent);
  for (const row of tbody.rows) {
    Array.from(row.cells).forEach((cell, i) => { if (cell.colSpan === 1) cell.dataset.label = heads[i] ?? ""; });
  }
}

function fillActions(actions) {
  const select = $("audit-filter").action;
  const current = select.value;
  // keep the chosen action even when it has been pruned from the log meanwhile
  const names = current && !actions.includes(current) ? [current, ...actions] : actions;
  select.replaceChildren(select.options[0], ...names.map((a) => el("option", { value: a }, a)));
  select.value = current;
}

function showStatus() {
  $("audit-status").textContent = t("admin.audit.shown", { count: shown });
  $("audit-more").hidden = nextBefore === null;
}

/** Load the newest entries (again), replacing the table. */
async function loadAudit() {
  const mine = ++generation;
  showMessage($("audit-msg"), "");
  const data = await api("GET", `/admin/audit?${filterParams()}`);
  if (mine !== generation) return;
  fillActions(data.actions);
  nextBefore = data.next_before;
  shown = data.entries.length;
  const empty = t(filtered() ? "admin.audit.noMatch" : "admin.audit.none");
  $("audit").replaceChildren(...(shown ? data.entries.map(entryRow)
    : [el("tr", {}, el("td", { colspan: 4, class: "muted" }, empty))]));
  labelCells($("audit"));
  showStatus();
}

async function loadOlder() {
  if (nextBefore === null) return;
  const mine = generation;
  const button = $("audit-more");
  button.disabled = true;
  try {
    const params = filterParams();
    params.set("before", String(nextBefore));
    const data = await api("GET", `/admin/audit?${params}`);
    if (mine !== generation) return;
    nextBefore = data.next_before;
    if (data.entries.length) {
      if (!shown) $("audit").replaceChildren();
      $("audit").append(...data.entries.map(entryRow));
      shown += data.entries.length;
      labelCells($("audit"));
    }
    showStatus();
  } catch (err) {
    await AdminShell.handle(err, $("audit-msg"));
  } finally {
    button.disabled = false;
  }
}

function reload() {
  loadAudit().catch((err) => AdminShell.handle(err, $("audit-msg")));
}

document.addEventListener("DOMContentLoaded", () => {
  document.title = t("admin.audit.pageTitle");
  const form = $("audit-filter");
  let typing = null;
  form.addEventListener("submit", (event) => { event.preventDefault(); clearTimeout(typing); reload(); });
  form.q.addEventListener("input", () => { clearTimeout(typing); typing = setTimeout(reload, 300); });
  form.action.addEventListener("change", reload);
  form.security.addEventListener("change", reload);
  $("refresh-audit").addEventListener("click", reload);
  $("audit-more").addEventListener("click", loadOlder);
  AdminShell.start({ onSession: loadAudit });
});
