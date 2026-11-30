"use strict";

/* /admin/audit: the audit log, newest first, with filters and older entries on demand.
 * The server decides which entries are security-relevant (security.is_security_relevant). */

const PAGE_SIZE = 200;

// "Load older entries" continues with the filters that produced the page, never with the
// form's current values: {before, params}, or null when there is nothing older (or a new
// list is on its way). Every filter edit or reload drops it at once and bumps `generation`,
// so an answer that arrives later is thrown away instead of being appended to the new list.
let cursor = null;
let shown = 0;
let generation = 0;

function invalidate() {
  generation += 1;
  cursor = null;
  $("audit-more").hidden = true;
}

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
  $("audit-more").hidden = cursor === null;
}

/** Load the newest entries (again), replacing the table. */
async function loadAudit() {
  invalidate();
  const mine = generation;
  const params = filterParams();
  showMessage($("audit-msg"), "");
  const data = await api("GET", `/admin/audit?${params}`);
  if (mine !== generation) return;
  fillActions(data.actions);
  cursor = data.next_before === null ? null : { before: data.next_before, params };
  shown = data.entries.length;
  const empty = t(filtered() ? "admin.audit.noMatch" : "admin.audit.none");
  $("audit").replaceChildren(...(shown ? data.entries.map(entryRow)
    : [el("tr", {}, el("td", { colspan: 4, class: "muted" }, empty))]));
  labelCells($("audit"));
  showStatus();
}

async function loadOlder() {
  if (cursor === null) return;
  const mine = generation;
  const { before, params } = cursor;
  const button = $("audit-more");
  button.disabled = true;
  try {
    const query = new URLSearchParams(params);
    query.set("before", String(before));
    const data = await api("GET", `/admin/audit?${query}`);
    if (mine !== generation) return;
    cursor = data.next_before === null ? null : { before: data.next_before, params };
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
  // the list no longer matches the form: no more pages from the old filters while typing
  form.q.addEventListener("input", () => { invalidate(); clearTimeout(typing); typing = setTimeout(reload, 300); });
  form.action.addEventListener("change", reload);
  form.security.addEventListener("change", reload);
  $("refresh-audit").addEventListener("click", reload);
  $("audit-more").addEventListener("click", loadOlder);
  AdminShell.start({ onSession: loadAudit });
});
