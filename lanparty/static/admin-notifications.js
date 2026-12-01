"use strict";

/* /admin/notifications: the logged-in admin's own notifications (which kinds by mail
 * or webhook, where they go, the webhook's signing secret, tests and recent requests). */

let state = null;          // the last answer of GET /admin/notifications
let prefsDirty = false;
let targetsDirty = false;
let accountId;             // whose settings the forms hold; unsaved edits belong to this account

// webhook "type" → the notification's name
const TYPE_KINDS = {
  "registration.confirmed": "registration_confirmed",
  "seat.selected": "seat_selected",
  "seat.changed": "seat_changed",
  "registration.opened": "registration_opened",
  test: "test",
};

const utc = (text) => text.replace(" ", "T") + "Z";

/** Phone layout: each cell shows its column name (table.stack). */
function labelRows(tbody) {
  const heads = Array.from(tbody.closest("table").querySelectorAll("thead th"), (th) => th.textContent);
  for (const row of tbody.rows) {
    Array.from(row.cells).forEach((cell, i) => { if (cell.colSpan === 1) cell.dataset.label = heads[i] ?? ""; });
  }
}

function renderPrefs() {
  const rows = state.kinds.map((kind) => el("tr", {},
    el("td", {}, el("strong", {}, t(`admin.notify.kind.${kind}`)), el("br"),
      el("small", { class: "muted" }, t(`admin.notify.kindHelp.${kind}`))),
    ...state.channels.map((channel) => {
      const box = el("input", {
        type: "checkbox", name: `${kind}:${channel}`,
        "aria-label": `${t(`admin.notify.kind.${kind}`)}: ${t(`admin.notify.channel.${channel}`)}`,
      });
      box.checked = state.prefs[kind][channel];
      return el("td", {}, box);
    })));
  $("prefs").replaceChildren(...rows);
  labelRows($("prefs"));
}

/** Hints about choices that can't work yet (with the form's current, maybe unsaved, ticks). */
function renderNotes() {
  const ticked = (channel) => state.kinds.some((kind) => $("prefs-form").elements[`${kind}:${channel}`]?.checked);
  const notes = [];
  if (ticked("mail") && !state.mail_ready) notes.push(t("admin.notify.mailNotReady"));
  if (ticked("mail") && !state.email) notes.push(t("admin.notify.noEmail"));
  if (ticked("webhook") && !state.webhook_url) notes.push(t("admin.notify.noWebhook"));
  $("prefs-notes").replaceChildren(...notes.map((text) => el("li", { class: "check warn" }, text)));
}

function renderTargets() {
  const form = $("targets-form");
  if (!targetsDirty) {
    form.email.value = state.email;
    form.webhook_url.value = state.webhook_url;
  }
  $("secret-row").hidden = !state.webhook_secret;
  $("secret").value = state.webhook_secret;
  $("test-mail").disabled = !(state.mail_ready && state.email);
  $("test-webhook").disabled = !state.webhook_url;
}

function deliveryState(d) {
  if (d.sent_at) return t("admin.notify.delivered", { date: formatDateTime(utc(d.sent_at)) });
  if (d.given_up) return t("admin.mailPage.givenUp", { error: d.last_error || "?" });
  if (d.last_error) return t("admin.mailPage.retrying", { count: d.attempts, error: d.last_error });
  return t("admin.mailPage.waiting");
}

function renderDeliveries() {
  const rows = state.deliveries.map((d) => el("tr", {},
    el("td", { class: "nowrap small" }, formatDateTime(utc(d.created_at))),
    el("td", {}, TYPE_KINDS[d.kind] ? t(`admin.notify.kind.${TYPE_KINDS[d.kind]}`) : d.kind),
    el("td", { class: d.given_up ? "warning" : "" }, deliveryState(d))));
  $("deliveries").replaceChildren(...(rows.length ? rows
    : [el("tr", {}, el("td", { colspan: 3, class: "muted" }, t("admin.notify.noDeliveries")))]));
  labelRows($("deliveries"));
  // counted over the whole queue: an old failure may be beyond the newest rows shown
  $("retry").disabled = !(state.given_up > 0);
}

/** Another admin logged in in this tab: drop the previous one's unsaved edits and
 * typed password, so they are neither shown to nor saved for the new account. */
function forgetDrafts() {
  prefsDirty = false;
  targetsDirty = false;
  $("prefs-form").reset();
  $("targets-form").reset();
  for (const id of ["prefs-msg", "targets-msg", "test-msg", "deliveries-msg"]) showMessage($(id), "");
}

function render(data) {
  if (accountId !== undefined && data.admin_id !== accountId) forgetDrafts();
  accountId = data.admin_id;
  state = data;
  $("no-account").hidden = data.account;
  $("notify-area").hidden = !data.account;
  if (!data.account) return;
  if (!prefsDirty) renderPrefs();
  renderNotes();
  renderTargets();
  renderDeliveries();
}

async function load() {
  render(await api("GET", "/admin/notifications"));
}

/** Run ``action`` with ``form``'s controls locked, so a pending save can't be edited or sent twice. */
async function locked(form, action) {
  const controls = Array.from(form.elements).filter((c) => !c.disabled);
  controls.forEach((c) => (c.disabled = true));
  try {
    return await action();
  } finally {
    controls.forEach((c) => (c.disabled = false));
  }
}

document.addEventListener("DOMContentLoaded", () => {
  document.title = t("admin.notify.pageTitle");

  $("prefs-form").addEventListener("input", () => { prefsDirty = true; renderNotes(); });
  $("prefs-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.target;
    const prefs = {};
    for (const kind of state.kinds) {
      prefs[kind] = {};
      for (const channel of state.channels) prefs[kind][channel] = form.elements[`${kind}:${channel}`].checked;
    }
    showMessage($("prefs-msg"), "");
    await locked(form, async () => {
      try {
        const data = await api("PUT", "/admin/notifications/prefs", { prefs });
        prefsDirty = false;
        render(data);
        showMessage($("prefs-msg"), t("admin.cfg.saved"), "success");
      } catch (err) {
        await AdminShell.handle(err, $("prefs-msg"));
      }
    });
  });

  $("targets-form").addEventListener("input", (event) => {
    if (event.target.name !== "current") targetsDirty = true;
  });
  $("targets-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.target;
    showMessage($("targets-msg"), "");
    await locked(form, async () => {
      try {
        const data = await api("PUT", "/admin/notifications/targets", {
          email: form.email.value.trim(), webhook_url: form.webhook_url.value.trim(), current: form.current.value,
        });
        form.current.value = "";
        targetsDirty = false;
        render(data);
        showMessage($("targets-msg"), t("admin.cfg.saved"), "success");
      } catch (err) {
        await AdminShell.handle(err, $("targets-msg"));
      }
    });
  });

  $("renew-secret").addEventListener("click", async () => {
    const current = $("targets-form").current;
    if (!current.value) {
      showMessage($("targets-msg"), t("admin.notify.passwordFirst"));
      current.focus();
      return;
    }
    if (!confirm(t("admin.notify.confirmRenew"))) return;
    try {
      render(await api("POST", "/admin/notifications/secret", { current: current.value }));
      current.value = "";
      showMessage($("targets-msg"), t("admin.notify.secretRenewed"), "success");
    } catch (err) {
      await AdminShell.handle(err, $("targets-msg"));
    }
  });

  for (const channel of ["mail", "webhook"]) {
    $(`test-${channel}`).addEventListener("click", async (event) => {
      const button = event.target;
      button.disabled = true;
      showMessage($("test-msg"), t("admin.mailPage.sending"), "info");
      try {
        const { server_reply: reply } = await api("POST", "/admin/notifications/test", { channel });
        showMessage($("test-msg"), t("admin.notify.testSent")
          + (reply ? " " + t("admin.notify.serverReply", { reply }) : ""), "success");
      } catch (err) {
        await AdminShell.handle(err, $("test-msg"));
      } finally {
        button.disabled = false;
        if (state) renderTargets();
      }
      load().catch(() => {});
    });
  }

  $("refresh").addEventListener("click", () => load().catch((err) => AdminShell.handle(err, $("deliveries-msg"))));
  $("retry").addEventListener("click", async () => {
    try {
      const { retried } = await api("POST", "/admin/notifications/retry");
      showMessage($("deliveries-msg"), t("admin.notify.retried", { count: retried }), "success");
      await load();
    } catch (err) {
      await AdminShell.handle(err, $("deliveries-msg"));
    }
  });

  AdminShell.start({
    onSession: load,
    unsaved: () => prefsDirty || targetsDirty,
    // the session ended: a typed password must not wait in the form for whoever logs in next
    // and nothing shows again until the next load has checked whose account it is
    onLogout: () => {
      $("targets-form").current.value = "";
      $("notify-area").hidden = true;
    },
  });
});
