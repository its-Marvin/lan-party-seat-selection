"use strict";

/* The pages linked in the public footer: /open-source and /imprint. */

const $ = (id) => document.getElementById(id);
// SPDX ids link to their license text; the others are words to translate
const LICENSE_WORDS = { "Public domain": "pub.oss.publicDomain", DFSG: "pub.oss.variousLicenses" };
const USES = {
  runtime: "pub.oss.use.runtime",
  database: "pub.oss.use.database",
  web: "pub.oss.use.web",
  server: "pub.oss.use.server",
  image: "pub.oss.use.image",
};

function licenseNode(license) {
  if (LICENSE_WORDS[license]) return document.createTextNode(t(LICENSE_WORDS[license]));
  return el("a", { href: `https://spdx.org/licenses/${encodeURIComponent(license)}.html` }, license);
}

async function showOpenSource() {
  document.title = t("pub.oss.pageTitle");
  try {
    const data = await api("GET", "/open-source");
    $("oss-app").replaceChildren(...tNodes("pub.oss.app", {
      license: el("a", { href: `${data.repository}/blob/main/LICENSE` }, data.license),
      repository: el("a", { href: data.repository }, t("pub.oss.repository")),
    }));
    $("oss-list").replaceChildren(...data.components.map((c) => el("li", {},
      el("a", { href: c.url }, el("strong", {}, c.name)),
      el("span", {}, licenseNode(c.license)),
      el("span", { class: "muted" }, t(USES[c.use] ?? c.use)),
    )));
  } catch (err) {
    showMessage($("oss-msg"), err.message);
  }
}

async function showImprint() {
  document.title = t("pub.imprint.pageTitle");
  try {
    $("imprint-text").textContent = (await api("GET", "/imprint")).text;
  } catch (err) {
    showMessage($("imprint-msg"), err.status === 404 ? t("pub.imprint.missing") : err.message);
  }
}

document.addEventListener("DOMContentLoaded", () => {
  if ($("oss-list")) showOpenSource();
  if ($("imprint-text")) showImprint();
  api("GET", "/info", undefined, { background: true })
    .then((info) => { $("imprint-link").hidden = !info.imprint; })
    .catch(() => {});
});
