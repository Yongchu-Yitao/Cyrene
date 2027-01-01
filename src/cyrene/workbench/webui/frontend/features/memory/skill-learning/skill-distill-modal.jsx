import { workbenchServices } from "../../../shared/runtime/services.jsx"
import { WbModalHeader } from "../../../shared/feedback/modal-parts.jsx"
import {
  generateSkillDraft,
  listChatRoundsForSkills,
  listProjectChatsForSkills,
  saveSkillDraft,
} from "./api.mjs"

var useState = React.useState;
var useEffect = React.useEffect;
var useRef = React.useRef;
var h = React.createElement;

function useSkillT() {
  var i18n = workbenchServices.i18n().use();
  return function (key, fallback, params) { return i18n.t(key, params || null, fallback); };
}

function SkillBadgeIcon() {
  return h("svg", {
    viewBox: "0 0 24 24", width: 16, height: 16, fill: "none",
    stroke: "currentColor", strokeWidth: 1.9, strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": "true",
  }, h("path", { d: "M12 3.6 14 9.4 20 11l-6 1.6L12 18l-2-5.4L4 11l6-1.6Z" }));
}

function parseFrontmatterDescription(md) {
  var match = String(md || "").match(/^---\s*\n([\s\S]*?)\n---/);
  if (!match) return "";
  var line = match[1].split("\n").find(function (l) { return /^\s*description\s*:/i.test(l); });
  if (!line) return "";
  return line.replace(/^\s*description\s*:\s*/i, "").trim().replace(/^["']|["']$/g, "");
}

function renderDraftPreviewHtml(draft, triggerHeading) {
  var raw = String((draft && draft.skill_md) || "");
  var desc = parseFrontmatterDescription(raw) || String((draft && draft.description) || "").trim();
  var body = raw.replace(/^---[\s\S]*?---\s*/, "").trim();
  var source = body;
  if (desc && body.indexOf(desc) < 0) {
    source = "### " + triggerHeading + "\n\n" + desc + (body ? "\n\n" + body : "");
  }
  return workbenchServices.markdown().renderRich(source);
}

function buildLineDiff(oldText, newText) {
  var oldLines = String(oldText || "").split("\n");
  var newLines = String(newText || "").split("\n");
  var oldSet = new Set(oldLines);
  var newSet = new Set(newLines);
  var rows = [];
  oldLines.forEach(function (line, index) {
    if (line.trim() && !newSet.has(line)) rows.push({ key: "d-" + index, line: line, kind: "del" });
  });
  newLines.forEach(function (line, index) {
    var added = Boolean(line.trim()) && !oldSet.has(line);
    rows.push({ key: "n-" + index, line: line, kind: added ? "add" : "ctx" });
  });
  return rows;
}

function formatShortTime(value) {
  if (!value) return "";
  var d = new Date(value);
  if (isNaN(d.getTime())) return String(value).slice(0, 16);
  var pad = function (n) { return (n < 10 ? "0" : "") + n; };
  return (d.getMonth() + 1) + "-" + pad(d.getDate()) + " " + pad(d.getHours()) + ":" + pad(d.getMinutes());
}

function DistillPromptForm({ t, promptText, setPromptText, preferScript, setPreferScript }) {
  return h(React.Fragment, null,
    h("div", { className: "wb-modal-field" },
      h("label", { className: "wb-modal-label", htmlFor: "wb-skill-prompt-input" },
        t("memory.skillLearning.promptLabel", "Describe the workflow or rules to save as a skill")),
      h("textarea", {
        id: "wb-skill-prompt-input", rows: 6, value: promptText,
        placeholder: t("memory.skillLearning.promptPlaceholder", "Describe trigger conditions, key steps, conventions, or paste an SOP…"),
        onChange: function (e) { setPromptText(e.target.value); },
      })),
    h("label", { className: "wb-skill-check-row" },
      h("input", { type: "checkbox", checked: preferScript, onChange: function (e) { setPreferScript(e.target.checked); } }),
      h("span", null, t("memory.skillLearning.preferScript", "Generate helper script in scripts/ when suitable for local CLI/data work"))));
}

function DistillRoundCard({ t, round, checked, onToggle }) {
  var toolEntries = Object.keys(round.tool_counts || {});
  return h("label", { className: "wb-skill-round-row" + (checked ? " active" : "") },
    h("input", { type: "checkbox", checked: checked, onChange: function () { onToggle(round.round_id); } }),
    h("div", { className: "wb-skill-round-body" },
      h("p", null, round.user_preview || round.assistant_preview || round.round_id),
      h("div", { className: "wb-mem-item-tags" },
        toolEntries.slice(0, 5).map(function (toolName) {
          return h("span", { key: toolName, className: "wb-mem-chip slate" }, toolName + " ×" + round.tool_counts[toolName]);
        }),
        !toolEntries.length && h("span", { className: "wb-mem-chip ghost" }, t("memory.skillLearning.textRound", "Text round")))));
}

function DistillChatPicker({ t, chats, chatsLoading, selectedChatId, setSelectedChatId, rounds, roundsLoading, includeTextOnly, setIncludeTextOnly, selectedRoundIds, toggleRound, instruction, setInstruction }) {
  var chatList = chatsLoading
    ? h("div", { className: "wb-mem-empty-soft compact" }, t("common.loading", "Loading…"))
    : chats.length
      ? h("div", { className: "wb-skill-picker-list" }, chats.map(function (chat) {
          return h("button", {
            key: chat.id, type: "button",
            className: "wb-skill-picker-row" + (chat.id === selectedChatId ? " active" : ""),
            onClick: function () { setSelectedChatId(chat.id); },
          }, h("span", { className: "wb-skill-picker-title" }, chat.title || chat.id), h("small", null, formatShortTime(chat.updated_at)));
        }))
      : h("div", { className: "wb-mem-empty-soft compact" }, t("memory.skillLearning.noChats", "No conversations in this project yet."));

  var roundList = roundsLoading
    ? h("div", { className: "wb-mem-empty-soft compact" }, t("common.loading", "Loading…"))
    : rounds.length
      ? h("div", { className: "wb-skill-picker-list" }, rounds.map(function (round) {
          return h(DistillRoundCard, { key: round.round_id, t: t, round: round, checked: selectedRoundIds.indexOf(round.round_id) >= 0, onToggle: toggleRound });
        }))
      : h("div", { className: "wb-mem-empty-soft compact" }, t("memory.skillLearning.noRounds", "No extractable rounds in this conversation."));

  return h("div", { className: "wb-skill-picker-grid" },
    h("div", { className: "wb-skill-picker-col" },
      h("div", { className: "wb-modal-label" }, t("memory.skillLearning.selectChat", "Recent conversations")),
      chatList),
    h("div", { className: "wb-skill-picker-col" },
      h("div", { className: "wb-skill-picker-head" },
        h("span", { className: "wb-modal-label" }, t("memory.skillLearning.selectRounds", "Select rounds ({count} selected)", { count: selectedRoundIds.length })),
        h("label", { className: "wb-skill-check-row compact" },
          h("input", { type: "checkbox", checked: includeTextOnly, onChange: function (e) { setIncludeTextOnly(e.target.checked); } }),
          h("span", null, t("memory.skillLearning.showTextRounds", "Show text-only rounds")))),
      roundList,
      h("div", { className: "wb-modal-field wb-skill-instruction-field" },
        h("label", { className: "wb-modal-label", htmlFor: "wb-skill-instruction" }, t("memory.skillLearning.instructionLabel", "Additional guidance (optional)")),
        h("input", {
          id: "wb-skill-instruction", type: "text", value: instruction,
          placeholder: t("memory.skillLearning.instructionPlaceholder", "e.g. generalize file paths, include verification steps"),
          onChange: function (e) { setInstruction(e.target.value); },
        }))));
}

function DistillDraftMeta({ t, draft, mode, projectId, onUpdateField }) {
  var slug = String(draft.id || "").trim();
  return h(React.Fragment, null,
    h("div", { className: "wb-skill-draft-meta" },
      h("div", { className: "wb-modal-field" },
        h("label", { className: "wb-modal-label", htmlFor: "wb-skill-draft-name" }, t("memory.skillLearning.skillName", "Skill name")),
        h("input", { id: "wb-skill-draft-name", value: draft.name || "", onChange: function (e) { onUpdateField("name", e.target.value); } })),
      h("div", { className: "wb-modal-field" },
        h("label", { className: "wb-modal-label" }, t("memory.skillLearning.scope", "Scope")),
        h("div", { className: "wb-modal-seg" },
          h("button", { type: "button", className: (draft.scope || "project") === "project" ? "on" : "", disabled: !projectId, onClick: function () { onUpdateField("scope", "project"); } }, t("memory.skillLearning.scopeProject", "This project")),
          h("button", { type: "button", className: draft.scope === "global" ? "on" : "", onClick: function () { onUpdateField("scope", "global"); } }, t("memory.skillLearning.scopeGlobal", "Global"))))),
    h("div", { className: "wb-skill-slug-strip" },
      h("label", { htmlFor: "wb-skill-draft-id" }, t("memory.skillLearning.skillId", "Skill ID")),
      h("input", {
        id: "wb-skill-draft-id", className: "wb-skill-slug-input", value: draft.id || "",
        readOnly: mode === "refine", onChange: function (e) { onUpdateField("id", e.target.value); },
      }),
      slug && h("span", { className: "wb-skill-slug-hint" },
        t("memory.skillLearning.slashHint", "· invoke manually with /{id}", { id: slug }))));
}

function DistillDraftBody({ t, draft, draftTab, files, activeScriptIdx, setActiveScriptIdx, onUpdateField, onUpdateFile }) {
  if (draftTab === "diff") {
    return h("div", { className: "wb-skill-preview-card" },
      draft.change_summary && h("div", { className: "wb-skill-diff-note" }, draft.change_summary),
      h("div", { className: "wb-skill-diff-lines" }, buildLineDiff(draft.old_skill_md, draft.skill_md).map(function (row) {
        var prefix = row.kind === "add" ? "+ " : (row.kind === "del" ? "- " : "  ");
        var cls = "wb-skill-diff-line" + (row.kind === "add" ? " is-add" : (row.kind === "del" ? " is-del" : ""));
        return h("div", { key: row.key, className: cls }, prefix + row.line);
      })));
  }
  if (draftTab === "source") {
    return h("div", { className: "wb-skill-preview-card" },
      h("textarea", {
        className: "wb-skill-code-editor is-embedded", rows: 13, value: draft.skill_md || "",
        onChange: function (e) { onUpdateField("skill_md", e.target.value); },
      }));
  }
  if (draftTab === "scripts" && files.length > 0) {
    var active = files[activeScriptIdx] || files[0];
    return h("div", { className: "wb-skill-preview-card" },
      h("div", { className: "wb-skill-file-tabs is-card-head" }, files.map(function (file, idx) {
        return h("button", { key: file.path, type: "button", className: "wb-mem-tool" + (idx === activeScriptIdx ? " on" : ""), onClick: function () { setActiveScriptIdx(idx); } }, file.path);
      })),
      h("textarea", {
        className: "wb-skill-code-editor is-embedded", rows: 10, value: (active && active.content) || "",
        onChange: function (e) { onUpdateFile(activeScriptIdx, e.target.value); },
      }));
  }
  var triggerHeading = t("memory.skillLearning.triggerSection", "When to use");
  return h("div", { className: "wb-skill-preview-card" },
    h("div", {
      className: "wb-skill-md-preview is-unified markdown",
      dangerouslySetInnerHTML: { __html: renderDraftPreviewHtml(draft, triggerHeading) },
    }));
}

function DistillDraftTabs({ t, mode, draft, files, draftTab, setDraftTab }) {
  var items = [];
  if (mode === "refine" && draft.old_skill_md) items.push({ id: "diff", label: t("memory.skillLearning.tabDiff", "Diff") });
  items.push({ id: "preview", label: t("memory.skillLearning.tabPreview", "Preview") });
  items.push({ id: "source", label: t("memory.skillLearning.tabEdit", "Edit SKILL.md") });
  if (files.length > 0) items.push({ id: "scripts", label: t("memory.skillLearning.tabFiles", "Attached files ({count})", { count: files.length }) });
  return h("div", { className: "wb-modal-seg wb-skill-draft-tabs" }, items.map(function (tab) {
    return h("button", { key: tab.id, type: "button", className: draftTab === tab.id ? "on" : "", onClick: function () { setDraftTab(tab.id); } }, tab.label);
  }));
}

function DistillDraftReview({ t, draft, mode, projectId, draftTab, setDraftTab, activeScriptIdx, setActiveScriptIdx, regenFeedback, setRegenFeedback, generating, saving, onUpdateField, onUpdateFile, onRegenerate }) {
  var files = Array.isArray(draft.files) ? draft.files : [];
  var warnings = Array.isArray(draft.validation_warnings) ? draft.validation_warnings : [];
  return h("div", { className: "wb-modal-surface wb-skill-draft-surface" },
    h(DistillDraftMeta, { t: t, draft: draft, mode: mode, projectId: projectId, onUpdateField: onUpdateField }),
    warnings.length > 0 && h("div", { className: "wb-mem-error inline" }, warnings.map(function (w, i) { return h("div", { key: i }, w.path + ": " + w.warning); })),
    h(DistillDraftTabs, { t: t, mode: mode, draft: draft, files: files, draftTab: draftTab, setDraftTab: setDraftTab }),
    h(DistillDraftBody, { t: t, draft: draft, draftTab: draftTab, files: files, activeScriptIdx: activeScriptIdx, setActiveScriptIdx: setActiveScriptIdx, onUpdateField: onUpdateField, onUpdateFile: onUpdateFile }),
    h("div", { className: "wb-skill-regen-bar" },
      h("input", {
        type: "text", value: regenFeedback,
        placeholder: t("memory.skillLearning.regenPlaceholder", "Want adjustments? Add feedback and regenerate…"),
        onChange: function (e) { setRegenFeedback(e.target.value); },
      }),
      h("button", {
        type: "button", className: "wb-btn wb-skill-regen-btn", disabled: generating || saving,
        onClick: function () { onRegenerate(regenFeedback || "Refine and improve clarity."); },
      }, t("memory.skillLearning.regenerate", "Regenerate"))));
}

function DistillLoadingState({ t }) {
  return h("div", { className: "wb-modal-surface wb-skill-loading-surface" },
    h("div", { className: "wb-skill-loading-steps" },
      h("span", { className: "wb-skill-step-chip is-done" }, "✓ " + t("memory.skillLearning.stepRead", "Reading trajectory")),
      h("span", { className: "wb-skill-step-chip is-now" }, "◌ " + t("memory.skillLearning.stepDistill", "Distilling & redacting")),
      h("span", { className: "wb-skill-step-chip" }, t("memory.skillLearning.stepDraft", "Generating SKILL.md"))),
    h("div", { className: "wb-skill-preview-card wb-skill-skel-card" },
      h("div", { className: "wb-skill-skel is-title" }),
      h("div", { className: "wb-skill-skel is-block" }),
      h("div", { className: "wb-skill-skel is-line" }),
      h("div", { className: "wb-skill-skel is-line is-med" }),
      h("div", { className: "wb-skill-skel is-line is-short" })));
}

function useChatRoundsSource(enabled, projectId, selectedChatId, setSelectedChatId, includeTextOnly, setSelectedRoundIds, setError) {
  var [chats, setChats] = useState([]);
  var [chatsLoading, setChatsLoading] = useState(false);
  var [rounds, setRounds] = useState([]);
  var [roundsLoading, setRoundsLoading] = useState(false);

  useEffect(function () {
    if (!enabled) return undefined;
    var cancelled = false;
    setChatsLoading(true);
    listProjectChatsForSkills(projectId, 30)
      .then(function (data) {
        if (cancelled) return;
        var list = Array.isArray(data.chats) ? data.chats : [];
        setChats(list);
        if (!selectedChatId && list.length) setSelectedChatId(list[0].id);
      })
      .catch(function (err) { if (!cancelled) setError(err.message || String(err)); })
      .finally(function () { if (!cancelled) setChatsLoading(false); });
    return function () { cancelled = true; };
  }, [projectId, enabled]);

  useEffect(function () {
    if (!enabled || !selectedChatId) return undefined;
    var cancelled = false;
    setRoundsLoading(true);
    listChatRoundsForSkills(selectedChatId, includeTextOnly)
      .then(function (data) {
        if (cancelled) return;
        var list = Array.isArray(data.rounds) ? data.rounds : [];
        setRounds(list);
        setSelectedRoundIds(function (prev) {
          var valid = prev.filter(function (id) { return list.some(function (r) { return r.round_id === id; }); });
          return valid.length ? valid : (list.length ? [list[list.length - 1].round_id] : []);
        });
      })
      .catch(function (err) { if (!cancelled) setError(err.message || String(err)); })
      .finally(function () { if (!cancelled) setRoundsLoading(false); });
    return function () { cancelled = true; };
  }, [selectedChatId, includeTextOnly, enabled]);

  return { chats: chats, chatsLoading: chatsLoading, rounds: rounds, roundsLoading: roundsLoading };
}

function buildDraftRequest(form, mode, projectId, targetSkill, extraFeedback, draft) {
  return {
    mode: mode,
    project_id: projectId,
    chat_id: mode !== "from_prompt" ? form.selectedChatId : "",
    round_ids: mode !== "from_prompt" ? form.selectedRoundIds : [],
    instruction: form.instruction,
    prompt_text: form.promptText,
    target_skill_id: targetSkill ? targetSkill.id : "",
    prefer_script: form.preferScript,
    feedback: extraFeedback || "",
    previous_draft: extraFeedback && draft ? draft : null,
  };
}

function resolveModalTitle(t, mode, targetSkill, generating) {
  if (generating) return t("memory.skillLearning.generatingTitle", "Distilling skill");
  if (mode === "refine" && targetSkill) {
    return t("memory.skillLearning.refineTitle", "Refine skill: {name}", { name: targetSkill.name || targetSkill.id });
  }
  if (mode === "from_prompt") return t("memory.skillLearning.createFromPromptTitle", "Create skill from description");
  return t("memory.skillLearning.distillFromChatTitle", "Distill skill from conversation");
}

function resolveModalSubtitle(t, step, generating, draft) {
  if (generating) return t("memory.skillLearning.generatingHint", "Redacting credentials, structuring reusable steps, and checking script syntax.");
  if (step === 2 && draft) return t("memory.skillLearning.reviewSubtitle", "Review or adjust before saving and enabling");
  return t("memory.skillLearning.step1Subtitle", "Distill from conversation rounds or describe a workflow directly");
}

function canProceedFromStep1(mode, form) {
  if (mode === "from_prompt") return Boolean(form.promptText.trim());
  if (mode === "refine") return Boolean(form.selectedRoundIds.length || form.instruction.trim());
  return Boolean(form.selectedChatId && form.selectedRoundIds.length);
}

function useBrowserOverlayLock() {
  useEffect(function () {
    var overlays = typeof window !== "undefined" && window.CyreneUI && window.CyreneUI.browserOverlays;
    if (!overlays || typeof overlays.adjust !== "function") return undefined;
    overlays.adjust(1);
    return function () { overlays.adjust(-1); };
  }, []);
}

function resolveFooterHint(t, step, generating, hasDraft) {
  if (generating) return t("memory.skillLearning.generatingFootHint", "Generating draft — you can cancel anytime");
  if (step === 2 && hasDraft) return t("memory.skillLearning.reviewFootHint", "Active immediately; manage anytime in Memory → Skill Learning");
  return t("memory.skillLearning.step1FootHint", "On-demand distillation with primary model");
}

function resolveFooterPrimary({ t, step, saving, generating, canGenerate, hasDraft, onGenerate, onSave }) {
  if (step === 1) {
    return {
      label: t("memory.skillLearning.generateDraft", "Generate draft"),
      disabled: !canGenerate || generating,
      onClick: onGenerate,
    };
  }
  return {
    label: saving ? t("common.saving", "Saving…") : t("memory.skillLearning.saveSkill", "Save & enable"),
    disabled: generating || saving || !hasDraft,
    onClick: onSave,
  };
}

function DistillFooter(props) {
  var t = props.t;
  var showBack = props.step === 2 && !props.autoStart;
  var primary = resolveFooterPrimary(props);
  var leftNode = showBack
    ? h("button", { type: "button", className: "wb-btn ghost", disabled: props.saving, onClick: props.onBack }, t("memory.skillLearning.back", "Back"))
    : h("span", { className: "wb-skill-foot-hint" }, resolveFooterHint(t, props.step, props.generating, props.hasDraft));

  return h("div", { className: "wb-modal-foot is-between" },
    leftNode,
    h("div", { className: "wb-modal-foot-actions" },
      h("button", { type: "button", className: "wb-btn ghost", disabled: props.saving, onClick: props.onClose }, t("common.cancel", "Cancel")),
      h("button", { type: "button", className: "wb-btn primary", disabled: primary.disabled, onClick: primary.onClick }, primary.label)));
}

function DistillStepContent({ t, step, mode, targetSkill, projectId, form, patchForm, picker, toggleRound, ui, patchUi, setMode, onUpdateField, onUpdateFile, onRegenerate }) {
  if (step === 1) {
    return h("div", { className: "wb-modal-surface wb-skill-step-surface" },
      !targetSkill && h("div", { className: "wb-modal-field" },
        h("div", { className: "wb-modal-seg", role: "tablist" },
          h("button", { type: "button", role: "tab", "aria-selected": mode === "from_chat", className: mode === "from_chat" ? "on" : "", onClick: function () { setMode("from_chat"); patchUi({ error: "" }); } }, t("memory.skillLearning.modeFromChat", "From conversation")),
          h("button", { type: "button", role: "tab", "aria-selected": mode === "from_prompt", className: mode === "from_prompt" ? "on" : "", onClick: function () { setMode("from_prompt"); patchUi({ error: "" }); } }, t("memory.skillLearning.modeFromPrompt", "From description")))),
      mode === "from_prompt"
        ? h(DistillPromptForm, { t: t, promptText: form.promptText, setPromptText: function (v) { patchForm({ promptText: v }); }, preferScript: form.preferScript, setPreferScript: function (v) { patchForm({ preferScript: v }); } })
        : h(DistillChatPicker, {
            t: t, chats: picker.chats, chatsLoading: picker.chatsLoading, selectedChatId: form.selectedChatId,
            setSelectedChatId: function (v) { patchForm({ selectedChatId: v }); }, rounds: picker.rounds, roundsLoading: picker.roundsLoading,
            includeTextOnly: form.includeTextOnly, setIncludeTextOnly: function (v) { patchForm({ includeTextOnly: v }); },
            selectedRoundIds: form.selectedRoundIds, toggleRound: toggleRound, instruction: form.instruction, setInstruction: function (v) { patchForm({ instruction: v }); },
          }));
  }
  if (ui.generating) return h(DistillLoadingState, { t: t });
  if (ui.draft) {
    return h(DistillDraftReview, {
      t: t, draft: ui.draft, mode: mode, projectId: projectId, draftTab: ui.draftTab,
      setDraftTab: function (v) { patchUi({ draftTab: v }); }, activeScriptIdx: ui.activeScriptIdx,
      setActiveScriptIdx: function (v) { patchUi({ activeScriptIdx: v }); }, regenFeedback: ui.regenFeedback,
      setRegenFeedback: function (v) { patchUi({ regenFeedback: v }); }, generating: ui.generating, saving: ui.saving,
      onUpdateField: onUpdateField, onUpdateFile: onUpdateFile, onRegenerate: onRegenerate,
    });
  }
  return h("div", { className: "wb-modal-surface wb-skill-loading-box" }, h("p", null, ui.error || t("memory.skillLearning.noDraftYet", "No draft generated yet.")));
}

function buildSavePayload(draft, mode, projectId, targetSkill) {
  return {
    id: draft.id, name: draft.name, description: draft.description, skill_md: draft.skill_md,
    files: draft.files || [], scope: draft.scope || (projectId ? "project" : "global"), project_id: projectId,
    origin: targetSkill ? (targetSkill.origin || "learned") : "learned", tags: draft.tags || [],
    learned_from: draft.learned_from || null, replace: mode === "refine", enabled: true,
  };
}

function useDistillModalController(props) {
  var projectId = String(props.projectId || "");
  var targetSkill = props.targetSkill || null;
  var autoStart = Boolean(props.autoStart && props.initialChatId);
  var [mode, setMode] = useState(targetSkill ? "refine" : (props.initialMode || "from_chat"));
  var [step, setStep] = useState(autoStart ? 2 : 1);
  var [form, setForm] = useState(function () {
    return {
      selectedChatId: String(props.initialChatId || ""),
      selectedRoundIds: Array.isArray(props.initialRoundIds) ? props.initialRoundIds.filter(Boolean) : [],
      includeTextOnly: false, instruction: "", promptText: "", preferScript: false,
    };
  });
  var [ui, setUi] = useState({
    generating: false, saving: false, error: "", draft: null,
    draftTab: targetSkill ? "diff" : "preview", regenFeedback: "", activeScriptIdx: 0,
  });
  var abortRef = useRef(null);
  var autoTriggeredRef = useRef(false);

  useBrowserOverlayLock();
  function abortInFlight() {
    if (abortRef.current) { try { abortRef.current.abort(); } catch (_e) {} abortRef.current = null; }
  }
  useEffect(function () { return abortInFlight; }, []);

  function patchForm(patch) { setForm(function (prev) { return Object.assign({}, prev, patch); }); }
  function patchUi(patch) { setUi(function (prev) { return Object.assign({}, prev, patch); }); }

  var picker = useChatRoundsSource(
    mode !== "from_prompt" && !autoStart, projectId, form.selectedChatId,
    function (id) { patchForm({ selectedChatId: id }); }, form.includeTextOnly,
    function (u) { setForm(function (prev) { return Object.assign({}, prev, { selectedRoundIds: typeof u === "function" ? u(prev.selectedRoundIds) : u }); }); },
    function (err) { patchUi({ error: err }); }
  );

  function runGenerate(extraFeedback) {
    abortInFlight();
    var controller = typeof AbortController === "function" ? new AbortController() : null;
    abortRef.current = controller;
    patchUi({ error: "", generating: true });
    setStep(2);
    generateSkillDraft(buildDraftRequest(form, mode, projectId, targetSkill, extraFeedback, ui.draft), controller ? controller.signal : undefined)
      .then(function (data) {
        var nextDraft = data.draft || null;
        var nextTab = mode === "refine" && nextDraft && nextDraft.old_skill_md ? "diff" : "preview";
        patchUi({ draft: nextDraft, activeScriptIdx: 0, draftTab: nextTab, regenFeedback: "" });
      })
      .catch(function (err) { if (!err || err.name !== "AbortError") patchUi({ error: err.message || String(err) }); })
      .finally(function () { if (abortRef.current === controller) abortRef.current = null; patchUi({ generating: false }); });
  }

  useEffect(function () {
    if (autoStart && !autoTriggeredRef.current) { autoTriggeredRef.current = true; runGenerate(""); }
  }, [autoStart]);

  function handleClose() { abortInFlight(); if (props.onClose) props.onClose(); }
  function toggleRound(rid) {
    var exists = form.selectedRoundIds.indexOf(rid) >= 0;
    patchForm({ selectedRoundIds: exists ? form.selectedRoundIds.filter(function (x) { return x !== rid; }) : form.selectedRoundIds.concat([rid]) });
  }
  function updateDraftField(field, value) {
    setUi(function (prev) {
      if (!prev.draft) return prev;
      var nextDraft = Object.assign({}, prev.draft); nextDraft[field] = value;
      return Object.assign({}, prev, { draft: nextDraft });
    });
  }
  function updateDraftFile(index, content) {
    setUi(function (prev) {
      if (!prev.draft || !Array.isArray(prev.draft.files)) return prev;
      var files = prev.draft.files.map(function (f, i) { return i === index ? Object.assign({}, f, { content: content }) : f; });
      return Object.assign({}, prev, { draft: Object.assign({}, prev.draft, { files: files }) });
    });
  }
  function handleSave() {
    if (!ui.draft || !String(ui.draft.skill_md || "").trim()) return;
    patchUi({ saving: true, error: "" });
    saveSkillDraft(buildSavePayload(ui.draft, mode, projectId, targetSkill))
      .then(function (data) { if (props.onSaved) props.onSaved(data.skill); handleClose(); })
      .catch(function (err) { patchUi({ error: err.message || String(err) }); })
      .finally(function () { patchUi({ saving: false }); });
  }

  return {
    projectId: projectId, targetSkill: targetSkill, autoStart: autoStart, mode: mode, setMode: setMode,
    step: step, setStep: setStep, form: form, patchForm: patchForm, ui: ui, patchUi: patchUi, picker: picker,
    abortInFlight: abortInFlight, runGenerate: runGenerate, handleClose: handleClose, toggleRound: toggleRound,
    updateDraftField: updateDraftField, updateDraftFile: updateDraftFile, handleSave: handleSave,
  };
}

export function SkillDistillModal(props) {
  var t = useSkillT();
  var ctrl = useDistillModalController(props);
  var canSave = Boolean(ctrl.ui.draft && String(ctrl.ui.draft.skill_md || "").trim());

  return h("div", { className: "wb-mem-modal-scrim", onMouseDown: function (e) { if (e.target === e.currentTarget && !ctrl.ui.saving) ctrl.handleClose(); } },
    h("div", { className: "wb-mem-modal wb-skill-distill-modal", role: "dialog", "aria-modal": "true", "aria-labelledby": "wb-skill-distill-title", onKeyDown: function (e) { if (e.key === "Escape" && !ctrl.ui.saving) ctrl.handleClose(); } },
      h(WbModalHeader, {
        titleId: "wb-skill-distill-title",
        title: resolveModalTitle(t, ctrl.mode, ctrl.targetSkill, ctrl.ui.generating),
        subtitle: resolveModalSubtitle(t, ctrl.step, ctrl.ui.generating, ctrl.ui.draft),
        icon: h(SkillBadgeIcon),
        closeLabel: t("common.close", "Close"),
        onClose: ctrl.handleClose,
      }),
      h("div", { className: "wb-modal-body wb-skill-distill-body" },
        ctrl.ui.error && h("div", { className: "wb-mem-error inline" }, ctrl.ui.error),
        h(DistillStepContent, {
          t: t, step: ctrl.step, mode: ctrl.mode, targetSkill: ctrl.targetSkill, projectId: ctrl.projectId,
          form: ctrl.form, patchForm: ctrl.patchForm, picker: ctrl.picker, toggleRound: ctrl.toggleRound,
          ui: ctrl.ui, patchUi: ctrl.patchUi, setMode: ctrl.setMode,
          onUpdateField: ctrl.updateDraftField, onUpdateFile: ctrl.updateDraftFile, onRegenerate: ctrl.runGenerate,
        })),
      h(DistillFooter, {
        t: t, step: ctrl.step, autoStart: ctrl.autoStart, saving: ctrl.ui.saving, generating: ctrl.ui.generating,
        canGenerate: canProceedFromStep1(ctrl.mode, ctrl.form), hasDraft: canSave,
        onBack: function () { ctrl.abortInFlight(); ctrl.patchUi({ generating: false }); ctrl.setStep(1); },
        onClose: ctrl.handleClose, onGenerate: function () { ctrl.runGenerate(""); }, onSave: ctrl.handleSave,
      })));
}
