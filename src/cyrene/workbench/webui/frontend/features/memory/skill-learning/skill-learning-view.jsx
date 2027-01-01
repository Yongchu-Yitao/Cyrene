import { workbenchServices } from "../../../shared/runtime/services.jsx"
import { pathSurfaceContextProps } from "../../../shared/file-context-menu/surface-helpers.jsx"
import {
  deleteSkill,
  fetchSkillBundle,
  listLearnedAndVisibleSkills,
  updateSkill,
} from "./api.mjs"
import { SkillDistillModal } from "./skill-distill-modal.jsx"
import { SkillCommandIsland } from "../memory-toolbar.jsx"

var useState = React.useState;
var useEffect = React.useEffect;
var useMemo = React.useMemo;
var h = React.createElement;

function useSkillT() {
  var i18n = workbenchServices.i18n().use();
  return function (key, fallback, params) { return i18n.t(key, params || null, fallback); };
}

function svgIcon(props) {
  var children = Array.prototype.slice.call(arguments, 1);
  return h("svg", Object.assign({
    viewBox: "0 0 24 24", fill: "none", stroke: "currentColor",
    strokeWidth: props.strokeWidth || 1.8, strokeLinecap: "round", strokeLinejoin: "round",
    "aria-hidden": "true",
  }, props), children);
}

function sparkleIcon(size) {
  return svgIcon({ width: size || 17, height: size || 17 }, h("path", { d: "M12 3.6 14 9.4 20 11l-6 1.6L12 18l-2-5.4L4 11l6-1.6Z" }));
}

function formatRelTime(s, t) {
  if (!s) return "—";
  var d = new Date(s);
  if (isNaN(d.getTime())) return String(s);
  var now = new Date();
  var days = Math.round((new Date(now.getFullYear(), now.getMonth(), now.getDate()) - new Date(d.getFullYear(), d.getMonth(), d.getDate())) / 86400000);
  if (days === 0) return t("common.today", "Today");
  if (days === 1) return t("common.yesterday", "Yesterday");
  var pad = function (n) { return (n < 10 ? "0" : "") + n; };
  return (d.getFullYear() === now.getFullYear() ? "" : d.getFullYear() + "-") + pad(d.getMonth() + 1) + "-" + pad(d.getDate());
}

function renderMarkdownHtml(md) {
  var stripped = String(md || "").replace(/^---[\s\S]*?---\s*/, "");
  return workbenchServices.markdown().renderRich(stripped);
}

function skillBadges(t, item) {
  return {
    statusTone: item.enabled ? "green" : "slate",
    statusLabel: item.enabled ? t("common.enabled", "Enabled") : t("common.disabled", "Disabled"),
    scopeTone: item.scope === "project" ? "blue" : "violet",
    scopeLabel: item.scope === "project" ? t("memory.skillLearning.scopeProject", "This project") : t("memory.skillLearning.scopeGlobal", "Global"),
    originTone: item.origin === "learned" ? "accent" : "ghost",
    originLabel: item.origin === "learned" ? t("memory.skillLearning.originLearned", "Distilled") : t("memory.skillLearning.originExternal", "External"),
  };
}

function SkillMarkdownEditor({ t, mdDraft, setMdDraft, saving, onCancel, onSave }) {
  return h("div", { className: "wb-skill-editor-block" },
    h("textarea", { className: "wb-skill-code-editor", rows: 14, value: mdDraft, onChange: function (e) { setMdDraft(e.target.value); } }),
    h("div", { className: "wb-skill-editor-actions" },
      h("button", { type: "button", className: "wb-btn ghost", disabled: saving, onClick: onCancel }, t("common.cancel", "Cancel")),
      h("button", { type: "button", className: "wb-btn primary", disabled: saving || !mdDraft.trim(), onClick: onSave }, saving ? t("common.saving", "Saving…") : t("common.save", "Save"))));
}

function SkillMarkdownTab({ t, bundle, error, editingMd, mdDraft, setMdDraft, setEditingMd, saving, onSaveMd, onCopySlash }) {
  var badges = skillBadges(t, bundle);
  return h("div", { className: "wb-mem-detail-scroll" },
    error && h("div", { className: "wb-mem-error inline" }, error),
    h("div", { className: "wb-mem-detail-hero" },
      h("span", { className: "wb-mem-ico blue" }, sparkleIcon(17)),
      h("div", { className: "wb-skill-hero-copy" }, h("b", null, bundle.name || bundle.id), h("p", null, bundle.desc || "")),
      h("div", { className: "wb-mem-hero-actions" },
        !editingMd && h("button", {
          type: "button", className: "wb-mem-iconbtn", title: t("memory.skillLearning.editMd", "Edit SKILL.md"),
          onClick: function () { setMdDraft(String(bundle.skill_md || "")); setEditingMd(true); },
        }, svgIcon({ width: 15, height: 15 }, h("path", { d: "M12 20h9" }), h("path", { d: "M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z" }))))),
    h("div", { className: "wb-skill-quick-chips" },
      h("span", { className: "wb-mem-chip " + badges.statusTone }, badges.statusLabel),
      h("span", { className: "wb-mem-chip " + badges.scopeTone }, badges.scopeLabel),
      h("span", { className: "wb-mem-chip " + badges.originTone }, badges.originLabel),
      h("button", { type: "button", className: "wb-mem-chip ghost wb-skill-copy-chip", onClick: onCopySlash }, "/skill:" + bundle.id)),
    editingMd
      ? h(SkillMarkdownEditor, { t: t, mdDraft: mdDraft, setMdDraft: setMdDraft, saving: saving, onCancel: function () { setEditingMd(false); }, onSave: onSaveMd })
      : h("div", { className: "wb-skill-md-preview markdown", dangerouslySetInnerHTML: { __html: renderMarkdownHtml(bundle.skill_md) } }));
}

function SkillFilesTab({ t, attachedFiles, selectedFileIdx, setSelectedFileIdx, editingFile, setEditingFile, fileDraft, setFileDraft, saving, onSaveFile }) {
  if (!attachedFiles.length) {
    return h("div", { className: "wb-mem-detail-scroll" },
      h("div", { className: "wb-mem-empty-soft" }, h("p", null, t("memory.skillLearning.noAttachedFiles", "This skill consists only of SKILL.md without attached helper files."))));
  }
  var activeFile = attachedFiles[selectedFileIdx] || attachedFiles[0];
  var contentView = activeFile.binary
    ? h("div", { className: "wb-mem-empty-soft compact" }, t("memory.skillLearning.binaryFile", "Binary file ({size} bytes)", { size: activeFile.size || 0 }))
    : editingFile
      ? h("div", { className: "wb-skill-editor-block" },
          h("textarea", { className: "wb-skill-code-editor", rows: 12, value: fileDraft, onChange: function (e) { setFileDraft(e.target.value); } }),
          h("div", { className: "wb-skill-editor-actions" },
            h("button", { type: "button", className: "wb-btn ghost", disabled: saving, onClick: function () { setEditingFile(false); } }, t("common.cancel", "Cancel")),
            h("button", { type: "button", className: "wb-btn primary", disabled: saving, onClick: onSaveFile }, saving ? t("common.saving", "Saving…") : t("common.save", "Save"))))
      : h("div", { className: "wb-skill-file-viewer" },
          h("div", { className: "wb-skill-file-viewer-head" },
            h("code", null, activeFile.path),
            h("button", { type: "button", className: "wb-btn ghost", onClick: function () { setFileDraft(String(activeFile.content || "")); setEditingFile(true); } }, t("common.edit", "Edit"))),
          h("pre", { className: "wb-skill-code-pre" }, activeFile.content || ""));

  return h("div", { className: "wb-mem-detail-scroll" },
    h("div", { className: "wb-skill-files-editor" },
      h("div", { className: "wb-skill-file-tabs" }, attachedFiles.map(function (file, idx) {
        return h("button", { key: file.path, type: "button", className: "wb-mem-tool" + (idx === selectedFileIdx ? " on" : ""), onClick: function () { setSelectedFileIdx(idx); setEditingFile(false); } }, file.path);
      })),
      contentView));
}

function SkillMetaTab({ t, bundle, projectId }) {
  var learnedFrom = bundle.learned_from && typeof bundle.learned_from === "object" ? bundle.learned_from : null;
  var roundSuffix = learnedFrom && Array.isArray(learnedFrom.round_ids) && learnedFrom.round_ids.length
    ? " · " + t("memory.skillLearning.roundCount", "{count} rounds", { count: learnedFrom.round_ids.length }) : "";
  return h("div", { className: "wb-mem-detail-scroll" },
    h("div", { className: "wb-mem-meta" },
      h("div", { className: "wb-mem-meta-row" }, h("label", null, t("memory.skillLearning.skillId", "Skill ID")), h("div", { className: "wb-mem-meta-val" }, h("code", null, bundle.id))),
      h("div", { className: "wb-mem-meta-row" }, h("label", null, t("memory.skillLearning.scope", "Scope")), h("div", { className: "wb-mem-meta-val" }, bundle.scope === "project" ? t("memory.skillLearning.scopeProject", "This project") : t("memory.skillLearning.scopeGlobal", "Global"))),
      h("div", { className: "wb-mem-meta-row" }, h("label", null, t("memory.source", "Source")), h("div", { className: "wb-mem-meta-val" }, bundle.origin === "learned" ? t("memory.skillLearning.originLearned", "Distilled") : t("memory.skillLearning.originExternal", "External"))),
      h("div", { className: "wb-mem-meta-row" }, h("label", null, t("memory.updatedAt", "Updated")), h("div", { className: "wb-mem-meta-val" }, formatRelTime(bundle.updated_at, t))),
      bundle.stored_path && h("div", { className: "wb-mem-meta-row" },
        h("label", null, t("memory.skillLearning.storedPath", "Path")),
        h("div", Object.assign({ className: "wb-mem-meta-val wb-skill-path-val" }, pathSurfaceContextProps(bundle.stored_path, { name: bundle.id })), bundle.stored_path))),
    learnedFrom && h("div", { className: "wb-mem-section" },
      h("div", { className: "wb-mem-section-head" }, t("memory.skillLearning.sourceChat", "Source conversation")),
      h("p", { className: "wb-mem-content-full" }, (learnedFrom.chat_title || learnedFrom.chat_id || "—") + roundSuffix),
      learnedFrom.chat_id && h("button", {
        type: "button", className: "wb-btn ghost",
        onClick: function () { window.dispatchEvent(new CustomEvent("cyrene:workbench-navigate", { detail: { type: "chat", chatId: learnedFrom.chat_id, projectId: projectId } })); },
      }, t("memory.skillLearning.openSourceChat", "Open conversation"))));
}

function SkillDetailFooter({ t, bundle, projectId, saving, onRefine, onToggleScope, onToggleEnabled }) {
  var isProject = bundle.scope === "project";
  var scopeIcon = isProject
    ? svgIcon({ width: 14, height: 14, strokeWidth: 1.9 },
        h("circle", { cx: 12, cy: 12, r: 9 }),
        h("path", { d: "M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18" }))
    : svgIcon({ width: 14, height: 14, strokeWidth: 1.9 },
        h("path", { d: "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z" }));
  var toggleIcon = svgIcon({ width: 14, height: 14, strokeWidth: 1.9 },
    h("path", { d: "M12 3v7M6.3 6.3a8 8 0 1 0 11.4 0" }));
  return h("div", { className: "wb-detail-quick-dock wb-skill-detail-foot", role: "group", "aria-label": t("workbenchChat.quickActions", "Quick actions") },
    h("div", { className: "wb-detail-quick-dock-head" },
      h("span", null, t("workbenchChat.quickActions", "Quick actions"))),
    h("div", { className: "wb-detail-quick-dock-row" },
      h("button", { type: "button", className: "wb-detail-quick-dock-btn", disabled: saving, onClick: function () { if (onRefine) onRefine(bundle); } },
        h("span", { className: "wb-detail-quick-dock-ico", "aria-hidden": "true" }, sparkleIcon(14)),
        h("span", { className: "wb-detail-quick-dock-label" }, t("memory.skillLearning.refine", "Refine"))),
      h("button", { type: "button", className: "wb-detail-quick-dock-btn", disabled: saving || (!projectId && !isProject), onClick: onToggleScope },
        h("span", { className: "wb-detail-quick-dock-ico", "aria-hidden": "true" }, scopeIcon),
        h("span", { className: "wb-detail-quick-dock-label" }, isProject ? t("memory.skillLearning.promoteGlobal", "Make global") : t("memory.skillLearning.restrictProject", "Project only"))),
      h("button", { type: "button", className: "wb-detail-quick-dock-btn", disabled: saving, onClick: onToggleEnabled },
        h("span", { className: "wb-detail-quick-dock-ico", "aria-hidden": "true" }, toggleIcon),
        h("span", { className: "wb-detail-quick-dock-label" }, bundle.enabled ? t("common.disable", "Disable") : t("common.enable", "Enable")))));
}

function SkillDetailPanel({ bundle, loading, projectId, onUpdated, onDeleted, onRefine }) {
  var t = useSkillT();
  var [panel, setPanel] = useState({ tab: "md", editingMd: false, mdDraft: "", fileIdx: 0, editingFile: false, fileDraft: "", saving: false, error: "" });
  function patchPanel(p) { setPanel(function (prev) { return Object.assign({}, prev, p); }); }

  useEffect(function () {
    patchPanel({ tab: "md", editingMd: false, editingFile: false, fileIdx: 0, error: "", mdDraft: bundle ? String(bundle.skill_md || "") : "" });
  }, [bundle ? bundle.id : ""]);

  if (!bundle) {
    return h("aside", { className: "wb-floating-detail-shell wb-mem-detail", "aria-label": t("memory.learning.detailPanel", "Skill details") },
      h("div", { className: "wb-floating-detail-card wb-mem-detail-card empty" },
        h("div", { className: "wb-detail-empty-state wb-mem-detail-ph" }, sparkleIcon(34),
          h("p", null, loading ? t("common.loading", "Loading…") : t("memory.learning.noSkillSelected", "Select a skill to view or edit SKILL.md.")))));
  }

  var attachedFiles = Array.isArray(bundle.attached_files) ? bundle.attached_files : [];
  function runUpdate(payload, onDone) {
    patchPanel({ saving: true, error: "" });
    updateSkill(bundle.id, payload)
      .then(function (data) { if (onDone) onDone(); if (onUpdated) onUpdated(data.skill); })
      .catch(function (err) { patchPanel({ error: err.message || String(err) }); })
      .finally(function () { patchPanel({ saving: false }); });
  }
  function saveFile() {
    var active = attachedFiles[panel.fileIdx] || attachedFiles[0];
    if (!active) return;
    var nextFiles = [{ path: active.path, content: panel.fileDraft }];
    runUpdate({ files: nextFiles }, function () {
      patchPanel({ editingFile: false });
      workbenchServices.feedback().showToast(t("memory.skillLearning.fileSavedToast", "File saved"), "info", { duration: 2000 });
    });
  }
  function confirmDelete() {
    workbenchServices.feedback().confirmModal({
      body: t("memory.learning.deleteSkillConfirm", "Delete skill \"{name}\"? This cannot be undone.", { name: bundle.name || bundle.id }),
      confirmLabel: t("common.delete", "Delete"), danger: true,
    }).then(function (ok) {
      if (!ok) return;
      patchPanel({ saving: true, error: "" });
      deleteSkill(bundle.id).then(function () { if (onDeleted) onDeleted(bundle.id); })
        .catch(function (err) { patchPanel({ error: err.message || String(err) }); })
        .finally(function () { patchPanel({ saving: false }); });
    });
  }
  function copySlash() {
    var cmd = "/skill:" + bundle.id;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(cmd).then(function () { workbenchServices.feedback().showToast(t("memory.skillLearning.copiedSlash", "Copied {cmd}", { cmd: cmd }), "info", { duration: 1800 }); }).catch(function () {});
    }
  }

  var tabs = [
    { id: "md", label: "SKILL.md", tone: "accent", meta: "", icon: svgIcon({ width: 15, height: 15 }, h("rect", { x: 4, y: 3.5, width: 16, height: 17, rx: 2.5 }), h("path", { d: "M8.5 8.5h7M8.5 12.5h7M8.5 16.5h4.5" })), body: h(SkillMarkdownTab, { t: t, bundle: bundle, error: panel.error, editingMd: panel.editingMd, mdDraft: panel.mdDraft, setMdDraft: function (v) { patchPanel({ mdDraft: v }); }, setEditingMd: function (v) { patchPanel({ editingMd: v }); }, saving: panel.saving, onSaveMd: function () { runUpdate({ skill_md: panel.mdDraft }, function () { patchPanel({ editingMd: false }); workbenchServices.feedback().showToast(t("memory.skillLearning.savedToast", "SKILL.md saved"), "info", { duration: 2000 }); }); }, onCopySlash: copySlash }) },
    { id: "files", label: t("memory.skillLearning.tabFiles", "Attached files ({count})", { count: attachedFiles.length }), tone: "blue", meta: "", icon: svgIcon({ width: 15, height: 15 }, h("path", { d: "M14 3.5H7.5A2.5 2.5 0 0 0 5 6v12a2.5 2.5 0 0 0 2.5 2.5h9A2.5 2.5 0 0 0 19 18V8.5Z" }), h("path", { d: "M14 3.5V8.5h5" })), body: h(SkillFilesTab, { t: t, attachedFiles: attachedFiles, selectedFileIdx: panel.fileIdx, setSelectedFileIdx: function (v) { patchPanel({ fileIdx: v }); }, editingFile: panel.editingFile, setEditingFile: function (v) { patchPanel({ editingFile: v }); }, fileDraft: panel.fileDraft, setFileDraft: function (v) { patchPanel({ fileDraft: v }); }, saving: panel.saving, onSaveFile: saveFile }) },
    { id: "meta", label: t("memory.skillLearning.tabMeta", "Source & info"), tone: "cyan", meta: "", icon: svgIcon({ width: 15, height: 15 }, h("circle", { cx: 12, cy: 12, r: 9 }), h("path", { d: "M12 10v6M12 7.5h.01" })), body: h(SkillMetaTab, { t: t, bundle: bundle, projectId: projectId }) },
  ];

  var nextScope = bundle.scope === "project" ? "global" : "project";
  return h("aside", { className: "wb-floating-detail-shell wb-mem-detail", "aria-label": t("memory.learning.detailPanel", "Skill details") },
    h("div", { className: "wb-floating-detail-card wb-mem-detail-card" },
      h("nav", { className: "wb-detail-accordion wb-mem-detail-tabs", "aria-label": t("memory.learning.detailPanel", "Skill details") },
        h("div", { className: "wb-detail-accordion-head wb-mem-detail-nav-head" },
          h("span", null, t("memory.learning.detailPanel", "Skill details")),
          h("button", { type: "button", className: "wb-detail-card-delete", title: t("common.delete", "Delete"), "aria-label": t("common.delete", "Delete"), disabled: panel.saving, onClick: confirmDelete },
            svgIcon({ width: 15, height: 15 }, h("path", { d: "M4 7h16M9 7V5h6v2M6 7l1 13h10l1-13" })))),
        h("div", { className: "wb-detail-accordion-list" }, tabs.map(function (item) {
          var expanded = panel.tab === item.id;
          return h("section", { key: item.id, className: "wb-detail-accordion-item" + (expanded ? " expanded" : "") },
            h("button", { type: "button", className: "wb-detail-accordion-trigger wb-mem-detail-tab" + (expanded ? " active" : ""), "aria-expanded": expanded, onClick: function () { patchPanel({ tab: expanded ? "" : item.id }); } },
              h("span", { className: "wb-detail-accordion-icon wb-mem-detail-tab-icon is-tone-" + item.tone }, item.icon),
              h("span", { className: "wb-detail-accordion-label" }, item.label),
              h("span", { className: "wb-detail-accordion-meta" }, item.meta || ""),
              svgIcon({ width: 14, height: 14 }, h("path", { d: "m9 18 6-6-6-6" }))),
            h("div", { className: "wb-detail-accordion-panel wb-mem-detail-tab-panel" + (expanded ? " open" : ""), "aria-hidden": !expanded },
              h("div", { className: "wb-detail-accordion-panel-inner" }, item.body)));
        }))),
      h(SkillDetailFooter, {
        t: t, bundle: bundle, projectId: projectId, saving: panel.saving, onRefine: onRefine,
        onToggleScope: function () { runUpdate({ scope: nextScope, project_id: nextScope === "project" ? projectId : "" }); },
        onToggleEnabled: function () { runUpdate({ enabled: !bundle.enabled }); },
      })));
}

function SkillListCard({ t, skill, active, onSelect, onToggle }) {
  var badges = skillBadges(t, skill);
  var fileCount = Math.max(0, (skill.files || []).length - 1);
  var iconTone = skill.origin === "learned" ? "accent" : "blue";
  return h("button", {
    type: "button",
    className: "wb-mem-item" + (active ? " active" : "") + (skill.enabled ? "" : " stale"),
    onClick: function () { onSelect(skill.id); },
  },
    h("span", { className: "wb-mem-ico " + iconTone }, sparkleIcon(17)),
    h("div", { className: "wb-mem-item-body" },
      h("div", { className: "wb-mem-item-top" },
        h("p", { className: "wb-mem-item-text" }, skill.name || skill.id),
        h("time", null, formatRelTime(skill.updated_at, t))),
      skill.desc && h("div", { className: "wb-learning-list-description" }, skill.desc),
      h("div", { className: "wb-mem-item-tags" },
        h("span", { className: "wb-mem-chip " + badges.scopeTone }, badges.scopeLabel),
        h("span", { className: "wb-mem-chip " + badges.originTone }, badges.originLabel),
        fileCount > 0 && h("span", { className: "wb-mem-chip slate" }, t("memory.skillLearning.attachedCount", "{count} files", { count: fileCount })),
        h("span", {
          role: "switch", "aria-checked": Boolean(skill.enabled),
          className: "wb-mem-chip " + badges.statusTone + " wb-skill-toggle-chip",
          onClick: function (event) { event.stopPropagation(); onToggle(skill); },
        }, badges.statusLabel))));
}

function SkillListBody({ t, loading, skills, visibleSkills, query, filter, selectedId, onSelect, onToggle, onOpenModal }) {
  if (loading && !skills.length) return h("div", { className: "wb-mem-empty" }, t("common.loading", "Loading…"));
  if (!visibleSkills.length) {
    return h("div", { className: "wb-mem-empty" },
      h("div", { className: "wb-mem-empty-icon" }, sparkleIcon(38)),
      h("p", null, query || filter !== "all" ? t("memory.skillLearning.noMatchingSkills", "No matching skills.") : t("memory.skillLearning.emptySkills", "No skills yet. Distill one from a conversation or describe one directly.")),
      h("div", { className: "wb-skill-empty-actions" },
        h("button", { type: "button", className: "wb-btn primary", onClick: function () { onOpenModal("from_chat"); } }, t("memory.skillLearning.distillFromChat", "Distill from chat")),
        h("button", { type: "button", className: "wb-btn ghost", onClick: function () { onOpenModal("from_prompt"); } }, t("memory.skillLearning.newFromPrompt", "New skill"))));
  }
  return h("div", { className: "wb-mem-list" }, visibleSkills.map(function (skill) {
    return h(SkillListCard, { key: skill.id, t: t, skill: skill, active: skill.id === selectedId, onSelect: onSelect, onToggle: onToggle });
  }));
}

function filterSkillsList(skills, query, filter) {
  var q = query.trim().toLowerCase();
  return skills.filter(function (s) {
    if (filter === "project" && s.scope !== "project") return false;
    if (filter === "global" && s.scope !== "global") return false;
    if (filter === "learned" && s.origin !== "learned") return false;
    if (!q) return true;
    return (String(s.name || "") + " " + String(s.id || "") + " " + String(s.desc || "") + " " + (s.tags || []).join(" ")).toLowerCase().indexOf(q) >= 0;
  });
}

export function SkillLearningWorkspace(props) {
  var t = useSkillT();
  var projectId = String(props.projectId || "");
  var [skills, setSkills] = useState([]);
  var [loading, setLoading] = useState(true);
  var [error, setError] = useState("");
  var [query, setQuery] = useState("");
  var [filter, setFilter] = useState("all");
  var [selectedId, setSelectedId] = useState("");
  var [bundle, setBundle] = useState(null);
  var [bundleLoading, setBundleLoading] = useState(false);
  var [modal, setModal] = useState(null);
  var [menu, setMenu] = useState("");

  function loadSkills() {
    setLoading(true); setError("");
    return listLearnedAndVisibleSkills(projectId)
      .then(function (data) {
        var list = Array.isArray(data.skills) ? data.skills : [];
        setSkills(list);
        setSelectedId(function (prev) { return prev && list.some(function (s) { return s.id === prev; }) ? prev : (list[0] ? list[0].id : ""); });
      })
      .catch(function (err) { setError(err.message || String(err)); })
      .finally(function () { setLoading(false); });
  }

  useEffect(function () { loadSkills(); }, [projectId]);
  useEffect(function () {
    function onRefresh() { loadSkills(); }
    window.addEventListener("cyrene:skills-updated", onRefresh);
    return function () { window.removeEventListener("cyrene:skills-updated", onRefresh); };
  }, [projectId]);
  useEffect(function () {
    if (!selectedId) { setBundle(null); return undefined; }
    var cancelled = false;
    setBundleLoading(true);
    fetchSkillBundle(selectedId).then(function (data) { if (!cancelled) setBundle(data.skill || null); })
      .catch(function () { if (!cancelled) setBundle(null); })
      .finally(function () { if (!cancelled) setBundleLoading(false); });
    return function () { cancelled = true; };
  }, [selectedId]);

  var visibleSkills = useMemo(function () { return filterSkillsList(skills, query, filter); }, [skills, query, filter]);
  function handleUpdated(updated) {
    if (!updated || !updated.id) return;
    setBundle(function (current) { return current && current.id === updated.id ? updated : current; });
    setSkills(function (prev) { return prev.map(function (s) { return s.id === updated.id ? Object.assign({}, s, updated) : s; }); });
  }
  function handleDeleted(removedId) {
    setBundle(null);
    setSkills(function (prev) { var next = prev.filter(function (s) { return s.id !== removedId; }); setSelectedId(next[0] ? next[0].id : ""); return next; });
  }

  var filterItems = [
    { id: "all", label: t("memory.skillLearning.filterAll", "All") },
    { id: "project", label: t("memory.skillLearning.scopeProject", "This project") },
    { id: "global", label: t("memory.skillLearning.scopeGlobal", "Global") },
    { id: "learned", label: t("memory.skillLearning.originLearned", "Distilled") },
  ];

  var mainCol = h("div", { className: "wb-mem-main wb-mem-learning-main" },
    h(SkillCommandIsland, {
      t: t, onExit: props.onExit,
      query: query, onQuery: setQuery,
      searchPlaceholder: t("memory.skillLearning.searchCountPlaceholder", "Search {count} skills…", { count: visibleSkills.length }),
      filter: filter, onFilter: setFilter, filterItems: filterItems,
      menu: menu, onMenu: setMenu,
      onOpenModal: function (mode) { setModal({ mode: mode, targetSkill: null }); },
    }),
    error && h("div", { className: "wb-mem-error" }, error),
    h("div", { className: "wb-mem-list-col" },
      h("div", { className: "wb-mem-scroll" }, h(SkillListBody, { t: t, loading: loading, skills: skills, visibleSkills: visibleSkills, query: query, filter: filter, selectedId: selectedId, onSelect: setSelectedId, onToggle: function (s) { updateSkill(s.id, { enabled: !s.enabled }).then(function (d) { handleUpdated(d.skill); }).catch(function (e) { setError(e.message || String(e)); }); }, onOpenModal: function (mode) { setModal({ mode: mode, targetSkill: null }); } }))));

  return h(React.Fragment, null,
    mainCol,
    h(SkillDetailPanel, { bundle: bundle, loading: bundleLoading, projectId: projectId, onUpdated: handleUpdated, onDeleted: handleDeleted, onRefine: function (target) { setModal({ mode: "refine", targetSkill: target }); } }),
    menu && h("div", { className: "wb-mem-scrim", onClick: function () { setMenu(""); } }),
    modal && h(SkillDistillModal, { projectId: projectId, initialMode: modal.mode, targetSkill: modal.targetSkill, onClose: function () { setModal(null); }, onSaved: function (saved) { loadSkills().then(function () { if (saved && saved.id) { setSelectedId(saved.id); setBundle(saved); } }); } }));
}
