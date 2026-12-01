"use strict";

/* /admin: login, then a summary of each admin area. */

async function loadOverview() {
  const data = await api("GET", "/admin/overview");
  const e = data.event;
  $("ov-event").textContent = e
    ? t("admin.overview.event", { name: e.name, status: t(`admin.status.${e.status}`), registered: e.registered,
        seated: e.seated, paid: e.paid })
    : t("admin.overview.noEvent", { count: data.events });
  $("ov-settings").textContent = data.settings.public_url
    ? t("admin.overview.settings", { url: data.settings.public_url, zone: data.settings.timezone || t("admin.overview.serverTime") })
    : t("admin.overview.settingsMissing");
  $("ov-settings").classList.toggle("warning", !data.settings.public_url && data.mail.switched_on);
  const m = data.mail;
  $("ov-mail").textContent = !m.switched_on ? t("admin.overview.mailOff")
    : m.problems.length ? t("admin.overview.mailIncomplete")
    : t("admin.overview.mailOn", { sent: m.sent_day, queued: m.queued, failed: m.failed });
  $("ov-mail").classList.toggle("warning", m.switched_on && (m.problems.length > 0 || m.failed > 0));
  $("ov-security").textContent = data.warnings
    ? t("admin.overview.warnings", { count: data.warnings }) : t("admin.overview.noWarnings");
  $("ov-security").classList.toggle("warning", data.warnings > 0);
  const n = data.notifications;
  const notes = !n ? [t("admin.overview.notifyNoAccount")]
    : !n.mail && !n.webhook ? [t("admin.overview.notifyOff")]
    : [t("admin.overview.notifyOn", { mail: n.mail, webhook: n.webhook })];
  if (n?.blocked) notes.push(t("admin.overview.notifyBlocked", { count: n.blocked }));
  if (n?.failed) notes.push(t("admin.overview.notifyFailed", { count: n.failed }));
  $("ov-notifications").textContent = notes.join(" ");
  $("ov-notifications").classList.toggle("warning", Boolean(n && (n.blocked || n.failed)));
  $("ov-audit").textContent = t("admin.overview.audit", { count: data.audit.count, security: data.audit.security });
}

document.addEventListener("DOMContentLoaded", () => {
  document.title = t("admin.pageTitle");
  AdminShell.start({ onSession: loadOverview });
});
