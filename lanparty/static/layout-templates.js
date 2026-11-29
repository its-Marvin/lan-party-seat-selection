"use strict";

/* Seat layout templates on /admin/events: load a template into the event the
 * layout editor shows (only before registration opens), save the event's
 * stored layout as a new template or over an existing one, delete templates.
 * The examples that come with the app are ordinary templates. */
window.LayoutTemplates = (() => {
  const byId = (id) => document.getElementById(id);
  const LOADABLE = ["draft", "upcoming"];   // same rule as the server
  const PREVIEW_MAX_U = 14, PREVIEW_MIN_U = 4;

  const st = {
    list: [],
    statusOf: new Map(),   // event id -> status, from the event list of admin-events.js
    busy: false,           // a save or delete is pending
    previewOf: null,       // template object the preview shows
  };

  const selected = () => st.list.find((tpl) => tpl.id === byId("template-select").value) || null;
  const editorEvent = () => window.LayoutEditor.eventId();
  const canLoadHere = () => LOADABLE.includes(st.statusOf.get(editorEvent()));
  /** Files with an unusable name ("invalid:…") or an unreadable folder have no template file to touch. */
  const hasFile = (tpl) => !!tpl && !tpl.id.includes(":");

  async function refresh(keep = byId("template-select").value) {
    const { templates } = await api("GET", "/admin/layout-templates", undefined, { background: true });
    st.list = templates;
    byId("template-select").replaceChildren(...templates.map((tpl) => el("option", { value: tpl.id },
      tpl.problem ? t("admin.template.unusable", { name: tpl.name }) : tpl.name)));
    if (templates.some((tpl) => tpl.id === keep)) byId("template-select").value = keep;
    render();
  }

  /** Called by admin-events.js whenever the event list is (re)loaded. */
  function setStatuses(events) {
    st.statusOf = new Map(events.map((e) => [e.id, e.status]));
    render();
  }

  function renderPreview(tpl, force = false) {
    if (tpl === st.previewOf && !force) return;
    st.previewOf = tpl;
    const box = byId("template-preview");
    box.hidden = !tpl?.layout;
    if (box.hidden) { box.replaceChildren(); return; }
    // fit the whole area into the panel width
    box.style.removeProperty("--u");
    const style = getComputedStyle(box);
    const available = box.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    const u = Math.max(PREVIEW_MIN_U, Math.min(PREVIEW_MAX_U, Math.floor(available / tpl.layout.area.width)));
    box.style.setProperty("--u", `${u}px`);
    box.replaceChildren(buildArea(tpl.layout));
  }

  function render() {
    const tpl = selected();
    const ready = window.LayoutEditor.isReady() && !window.LayoutEditor.isSaving();
    const info = byId("template-info");
    if (!tpl) info.textContent = st.list.length ? "" : t("admin.template.none");
    else if (tpl.problem) info.textContent = t("admin.template.problem", { problem: tpl.problem });
    else {
      info.textContent = [tpl.description, t("admin.template.summary", { groups: tpl.groups, seats: tpl.seats })]
        .filter(Boolean).join(" · ");
    }
    renderPreview(tpl);

    byId("load-template").disabled = !tpl || !!tpl.problem || !ready || !canLoadHere() || st.busy;
    byId("delete-template").hidden = !hasFile(tpl);
    byId("delete-template").disabled = st.busy;
    // templates are made from the stored layout, never from an unsaved draft
    byId("save-template").disabled = !ready || window.LayoutEditor.isDirty() || st.busy;
    // an open form follows the same rule (and stays locked while its own save runs)
    byId("template-form").querySelector("button.primary").disabled =
      !ready || window.LayoutEditor.isDirty() || st.busy;
    const hint = byId("template-hint");
    const status = st.statusOf.get(editorEvent());
    const text = window.LayoutEditor.isDirty() ? t("admin.template.saveFirst")
      : status && !canLoadHere() ? t("admin.template.notBeforeOpen") : "";
    hint.textContent = text;
    hint.hidden = !text;
  }

  async function onLoad() {
    const tpl = selected();
    const msg = byId("template-msg");
    showMessage(msg, "");
    if (!tpl) return;
    const question = window.LayoutEditor.isDirty() ? "admin.template.confirmLoadDirty" : "admin.template.confirmLoad";
    if (!confirm(t(question, { name: tpl.name }))) return;
    try {
      const res = await window.LayoutEditor.applyTemplate(tpl.id);
      if (!res) return;
      const moved = Object.keys(res.moved || {}).length;
      const movedText = moved ? t("editor.moved", { count: moved }) : "";
      showMessage(msg, t(res.changedMeanwhile ? "admin.template.loadedDropped" : "admin.template.loaded",
        { name: tpl.name, moved: movedText }), res.changedMeanwhile ? "info" : "success");
    } catch (err) {
      showMessage(msg, err.message);
      if (err.status === 401) document.dispatchEvent(new CustomEvent("admin-auth-required"));
    } finally {
      render();
    }
  }

  function openForm() {
    const form = byId("template-form");
    // offer to write over the selected template (keeps its file, e.g. an example)
    const tpl = selected();
    form.dataset.replace = hasFile(tpl) ? tpl.id : "";
    byId("template-replace-row").hidden = !hasFile(tpl);
    if (hasFile(tpl)) byId("template-replace-label").textContent = t("admin.template.replace", { name: tpl.name });
    form.replace.checked = false;
    form.hidden = false;
    form.name.focus();
  }

  function closeForm() {
    const form = byId("template-form");
    form.reset();
    form.hidden = true;
  }

  async function onSave(event) {
    event.preventDefault();
    const form = event.target;
    const msg = byId("template-msg");
    showMessage(msg, "");
    // not while the editor saves or loads a template: the stored layout is about to change
    if (!window.LayoutEditor.isReady() || window.LayoutEditor.isSaving() || window.LayoutEditor.isDirty()) {
      render();
      return;
    }
    const body = { name: form.name.value, description: form.description.value };
    if (form.replace.checked && form.dataset.replace) body.replace = form.dataset.replace;
    const path = `/admin/layout-templates?event=${encodeURIComponent(editorEvent())}`;
    st.busy = true;
    form.querySelectorAll("button, input").forEach((n) => (n.disabled = true));
    render();
    try {
      let res;
      try {
        res = await api("POST", path, body);
      } catch (err) {
        if (err.status !== 409 || !confirm(t("admin.template.confirmReplace", { name: body.name.trim() }))) throw err;
        res = await api("POST", path, { ...body, overwrite: true });
      }
      closeForm();
      await refresh(res.id);
      showMessage(msg, t("admin.template.saved", { name: body.name.trim() }), "success");
    } catch (err) {
      showMessage(msg, err.message);
      if (err.status === 401) document.dispatchEvent(new CustomEvent("admin-auth-required"));
    } finally {
      st.busy = false;
      form.querySelectorAll("button, input").forEach((n) => (n.disabled = false));
      render();
    }
  }

  async function onDelete() {
    const tpl = selected();
    const msg = byId("template-msg");
    showMessage(msg, "");
    if (!hasFile(tpl) || !confirm(t("admin.template.confirmDelete", { name: tpl.name }))) return;
    st.busy = true;
    render();
    try {
      await api("DELETE", `/admin/layout-templates/${encodeURIComponent(tpl.id)}`);
      await refresh();
      showMessage(msg, t("admin.template.deleted", { name: tpl.name }), "success");
    } catch (err) {
      showMessage(msg, err.message);
      if (err.status === 401) document.dispatchEvent(new CustomEvent("admin-auth-required"));
    } finally {
      st.busy = false;
      render();
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    byId("template-select").addEventListener("change", () => {
      showMessage(byId("template-msg"), "");
      if (!st.busy) closeForm();   // the form's "replace" option names the template selected when it opened
      render();
    });
    byId("load-template").addEventListener("click", onLoad);
    byId("delete-template").addEventListener("click", onDelete);
    byId("save-template").addEventListener("click", openForm);
    byId("cancel-template").addEventListener("click", closeForm);
    byId("template-form").addEventListener("submit", onSave);
    // replacing: start from the selected template's name and description
    byId("template-form").replace.addEventListener("change", (e) => {
      const tpl = st.list.find((x) => x.id === e.target.form.dataset.replace);
      if (!e.target.checked || !tpl) return;
      const form = e.target.form;
      if (!form.name.value.trim()) form.name.value = tpl.name;
      if (!form.description.value.trim()) form.description.value = tpl.description;
    });
    let width = 0;
    window.addEventListener("resize", () => {
      // re-fit the preview, but not on every pixel (and not on height-only changes)
      if (Math.abs(window.innerWidth - width) < 40) return;
      width = window.innerWidth;
      renderPreview(selected(), true);
    });
  });
  document.addEventListener("layout-editor-state", render);

  return { refresh, setStatuses };
})();
