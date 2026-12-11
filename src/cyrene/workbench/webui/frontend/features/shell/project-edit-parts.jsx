import { WbModalHeader } from "../../shared/feedback/modal-parts.jsx"

var PROJECT_EDIT_COLORS = ["#7c6cf0", "#3b82f6", "#22c08a", "#f5a623", "#ef4d57", "#a855f7"];

async function pickProjectWorkspaceDirectory() {
  if (window.cyrene && typeof window.cyrene.pickDirectory === "function") {
    var nativeResult = await window.cyrene.pickDirectory();
    if (nativeResult && nativeResult.path) return { path: nativeResult.path };
    if (nativeResult && nativeResult.error) return { error: nativeResult.error };
    return {};
  }
  var response = await fetch("/api/context/pick-directory", { method: "POST" });
  var payload = await response.json().catch(function () { return {}; });
  if (!response.ok) throw new Error(payload.error || payload.detail || ("HTTP " + response.status));
  return payload || {};
}

function ActionKindIcon({ kind }) {
  if (kind === "build") {
    return <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 3 4 7.5v9L12 21l8-4.5v-9L12 3Z"/><path d="M12 12 20 7.5M12 12v9M12 12 4 7.5"/></svg>;
  }
  if (kind === "test") {
    return <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M9 3h6M10 3v5.6L5.6 17a2 2 0 0 0 1.7 3h9.4a2 2 0 0 0 1.7-3L14 8.6V3"/><path d="M8.5 14h7"/></svg>;
  }
  if (kind === "preview") {
    return <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/></svg>;
  }
  return <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><polygon points="7 5 19 12 7 19 7 5"/></svg>;
}

function ProjectColorSwatches({ color, onChange, t }) {
  var current = String(color || PROJECT_EDIT_COLORS[0]).toLowerCase();
  var isCustom = PROJECT_EDIT_COLORS.indexOf(current) < 0;
  return (
    <div className="wb-pe-colors" role="radiogroup" aria-label={t("create.project.color")}>
      {PROJECT_EDIT_COLORS.map(function (hex) {
        var active = current === hex;
        return (
          <button
            key={hex}
            type="button"
            role="radio"
            aria-checked={active}
            className={"wb-pe-color" + (active ? " active" : "")}
            style={{ background: hex }}
            title={hex}
            onClick={function () { onChange(hex); }}
          >
            {active && <svg viewBox="0 0 16 16" width="11" height="11" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m3.5 8.5 3 3 6-6.5"/></svg>}
          </button>
        );
      })}
      <label className={"wb-pe-color is-custom" + (isCustom ? " active" : "")} style={isCustom ? { background: current } : undefined} title={t("create.project.customColor")}>
        <input className="workbench-project-color-input" type="color" value={color || "#22c08a"} onChange={function (e) { onChange(e.target.value); }} aria-label={t("create.project.customColor")} />
        {!isCustom && <svg viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><path d="M8 3.5v9M3.5 8h9"/></svg>}
      </label>
    </div>
  );
}

function ProjectActionCard({ action, index, onUpdate, onRemove, t }) {
  var kind = action.kind || "run";
  return (
    <div className={"workbench-project-action-row is-" + kind}>
      <div className="wb-pe-action-top">
        <span className={"wb-pe-kind-badge is-" + kind} aria-hidden="true">
          <ActionKindIcon kind={kind} />
        </span>
        <select
          className="wb-pe-kind-select"
          value={kind}
          aria-label={t("project.execution.kind")}
          onChange={function (e) { onUpdate(index, "kind", e.target.value); }}
        >
          <option value="run">{t("project.execution.kind.run")}</option>
          <option value="build">{t("project.execution.kind.build")}</option>
          <option value="test">{t("project.execution.kind.test")}</option>
          <option value="preview">{t("project.execution.kind.preview")}</option>
        </select>
        <input
          className="wb-pe-action-label"
          value={action.label}
          aria-label={t("project.execution.label")}
          placeholder={t("project.execution.label")}
          onChange={function (e) { onUpdate(index, "label", e.target.value); }}
        />
        <input
          className="wb-pe-mono wb-pe-action-program"
          value={action.program}
          aria-label={t("project.execution.program")}
          placeholder={t("project.execution.program")}
          onChange={function (e) { onUpdate(index, "program", e.target.value); }}
        />
        <input
          className="wb-pe-mono wb-pe-action-args"
          value={action.argsText}
          aria-label={t("project.execution.args")}
          placeholder={t("project.execution.args")}
          onChange={function (e) { onUpdate(index, "argsText", e.target.value); }}
        />
        <button
          type="button"
          className="wb-pe-action-del"
          aria-label={t("common.delete")}
          title={t("common.delete")}
          onClick={function () { onRemove(index); }}
        >
          <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M4 7h16M9 7V4h6v3m-8 0 1 13h8l1-13"/></svg>
        </button>
      </div>
      <div className="wb-pe-action-sub">
        <label className="wb-pe-mini-field">
          <span>{t("project.execution.cwd")}</span>
          <input
            className="wb-pe-mono"
            value={action.cwd}
            placeholder="."
            onChange={function (e) { onUpdate(index, "cwd", e.target.value); }}
          />
        </label>
        <label className="wb-pe-mini-field is-wide">
          <span>{t("project.execution.artifacts")}</span>
          <input
            className="wb-pe-mono"
            value={action.artifactPatternsText}
            placeholder="dist/**, build/**"
            onChange={function (e) { onUpdate(index, "artifactPatternsText", e.target.value); }}
          />
        </label>
        <label className="wb-pe-mini-field is-port">
          <span>{t("project.execution.port")}</span>
          <input
            className="wb-pe-mono"
            type="number"
            min="1"
            max="65535"
            value={action.previewPort}
            placeholder="—"
            onChange={function (e) { onUpdate(index, "previewPort", e.target.value); }}
          />
        </label>
        <label className={"workbench-project-action-check" + (action.longRunning ? " is-on" : "")}>
          <input
            type="checkbox"
            checked={action.longRunning}
            onChange={function (e) { onUpdate(index, "longRunning", e.target.checked); }}
          />
          <span className="wb-pe-switch" aria-hidden="true" />
          <span className="wb-pe-check-text">{t("project.execution.longRunning")}</span>
        </label>
      </div>
    </div>
  );
}

function ProjectExecutionSection({ actions, busy, detecting, onAdd, onDetect, onRemove, onUpdate, scope, setScope, t }) {
  return (
    <section className="wb-pe-section">
      <div className="workbench-project-execution-heading">
        <span className="wb-pe-section-title">
          <b>{t("project.execution.title")}</b>
          <small>{t("project.execution.optional")}</small>
          {actions.length > 0 && <span className="wb-pe-count">{actions.length}</span>}
        </span>
        <div className="wb-pe-section-actions">
          <button type="button" className="wb-pe-soft-btn" disabled={detecting || busy} onClick={onDetect}>
            <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16"/><path d="M16 16h5v5"/></svg>
            <span>{detecting ? t("common.loading") : t("project.execution.detect")}</span>
          </button>
          <button type="button" className="wb-pe-soft-btn is-accent" disabled={busy} onClick={onAdd}>
            <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>
            <span>{t("project.execution.add")}</span>
          </button>
        </div>
      </div>

      <div className="wb-pe-scope-row">
        <label htmlFor="workbench-project-execution-scope">{t("project.execution.scope")}</label>
        <input
          id="workbench-project-execution-scope"
          className="wb-pe-mono"
          value={scope}
          onChange={function (e) { setScope(e.target.value); }}
          placeholder="."
        />
      </div>

      <div className="workbench-project-actions" aria-label={t("project.execution.actions")}>
        {actions.length ? actions.map(function (action, index) {
          return <ProjectActionCard key={action.id + ":" + index} action={action} index={index} onUpdate={onUpdate} onRemove={onRemove} t={t} />;
        }) : (
          <div className="workbench-project-action-empty">
            <span>{t("project.execution.empty")}</span>
          </div>
        )}
      </div>
    </section>
  );
}

function ProjectBasicInfoSection({ name, setName, color, setColor, description, setDescription, workspacePath, setWorkspacePath, pickingPath, busy, onChoosePath, t }) {
  return (
    <section className="wb-pe-section">
      <div className="wb-pe-name-color-row">
        <div className="wb-pe-field">
          <label htmlFor="wb-pe-name">{t("create.project.name")}</label>
          <input id="wb-pe-name" value={name} maxLength={60} placeholder={t("create.project.namePlaceholder")} onChange={function (e) { setName(e.target.value); }} />
        </div>
        <div className="wb-pe-field wb-pe-color-field">
          <label>{t("create.project.color")}</label>
          <ProjectColorSwatches color={color} onChange={setColor} t={t} />
        </div>
      </div>
      <div className="wb-pe-field">
        <div className="wb-pe-label-row">
          <label htmlFor="wb-pe-desc">{t("create.project.description")}</label>
          <span className="wb-pe-counter">{description.length} / 240</span>
        </div>
        <textarea id="wb-pe-desc" value={description} rows={3} maxLength={240} placeholder={t("create.project.descriptionPlaceholder")} onChange={function (e) { setDescription(e.target.value); }} />
      </div>
      <div className="wb-pe-field">
        <label htmlFor="wb-pe-path">{t("create.project.workspacePath")}</label>
        <div className="wb-pe-path-row">
          <input id="wb-pe-path" className="wb-pe-mono" value={workspacePath} placeholder={t("create.project.selectWorkspacePath")} onChange={function (e) { setWorkspacePath(e.target.value); }} />
          <button type="button" className="wb-pe-soft-btn" disabled={pickingPath || busy} onClick={onChoosePath}>
            {pickingPath ? t("common.loading") : t("create.project.choosePath")}
          </button>
        </div>
      </div>
    </section>
  );
}

function ProjectMemoryHeader({ projectName, title, subtitle, busy, closeLabel, onClose }) {
  return (
    <WbModalHeader
      title={projectName + " · " + title}
      subtitle={subtitle}
      tone="violet"
      icon={<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M9.5 4.5a3.5 3.5 0 0 0-3.4 4.3A3.5 3.5 0 0 0 5 15.2a3.5 3.5 0 0 0 4.5 4.3V4.5Z" /><path d="M14.5 4.5a3.5 3.5 0 0 1 3.4 4.3 3.5 3.5 0 0 1 1.1 6.4 3.5 3.5 0 0 1-4.5 4.3V4.5Z" /><path d="M9.5 9.5h5M9.5 14.5h5" /></svg>}
      closeLabel={closeLabel}
      closeDisabled={busy}
      onClose={onClose}
    />
  );
}

function projectMemoryHistoryTags(version, formatDate, t) {
  var tags = [version.modifiedBy === "memory_agent" ? t("projectMemory.byAgent") : t("projectMemory.byUser")];
  var model = version.model || {};
  if (model.model) {
    var modelLabel = [model.provider, model.model, model.reasoningEffort].filter(Boolean).join(" · ");
    tags.push(t("projectMemory.model") + ": " + modelLabel);
  }
  var trigger = version.trigger || {};
  if (trigger.conversationId) {
    var turnLabel = trigger.turn ? t("projectMemory.turn", { turn: trigger.turn }) : "";
    tags.push(t("projectMemory.trigger") + ": " + [trigger.conversationId, trigger.roundId, turnLabel].filter(Boolean).join(" · "));
  }
  if (version.restoredFromModifiedAt) {
    tags.push(t("projectMemory.restoredFrom", { time: formatDate(version.restoredFromModifiedAt) }));
  }
  return tags;
}

function ProjectMemoryHistoryBanner({ version, formatDate, t }) {
  if (!version) return null;
  var tags = projectMemoryHistoryTags(version, formatDate, t);
  return (
    <div className="workbench-project-memory-selected-version">
      <b>{version.changeSummary || t("projectMemory.versionChange")}</b>
      {tags.map(function (item, idx) { return <span key={idx}>{item}</span>; })}
    </div>
  );
}

function ProjectMemoryFooterActions({ selectedVersion, busy, promptChanged, onCancelHistory, onRestore, onClose, onSave, t }) {
  if (selectedVersion) {
    return (
      <div className="workbench-project-memory-head-actions">
        <button type="button" className="wb-btn ghost" disabled={busy} onClick={onCancelHistory}>{t("common.cancel")}</button>
        <button type="button" className="wb-btn primary" disabled={busy} onClick={onRestore}>{busy ? t("settings.saving") : t("projectMemory.restore")}</button>
      </div>
    );
  }
  return (
    <div className="workbench-project-memory-head-actions">
      <button type="button" className="wb-btn ghost" disabled={busy} onClick={onClose}>{t("common.close")}</button>
      <button type="button" className="wb-btn primary" disabled={busy || !promptChanged} onClick={onSave}>{busy ? t("settings.saving") : t("common.save")}</button>
    </div>
  );
}

function ProjectMemoryFooter(props) {
  var author = props.modifiedBy === "memory_agent" ? props.t("projectMemory.byAgent") : props.t("projectMemory.byUser");
  var meta = props.modifiedAt ? props.formatDate(props.modifiedAt) + " · " + author : "";
  return (
    <div className="workbench-project-memory-foot">
      <div className="workbench-project-memory-foot-info">
        {props.error ? <span className="workbench-project-edit-error" role="alert">{props.error}</span> : meta ? <span>{meta}</span> : null}
      </div>
      <ProjectMemoryFooterActions {...props} />
    </div>
  );
}

export {
  PROJECT_EDIT_COLORS,
  pickProjectWorkspaceDirectory,
  ProjectBasicInfoSection,
  ProjectColorSwatches,
  ProjectExecutionSection,
  ProjectMemoryFooter,
  ProjectMemoryHeader,
  ProjectMemoryHistoryBanner,
}
