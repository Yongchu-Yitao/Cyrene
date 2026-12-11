import { workbenchServices } from "./shared/runtime/services.jsx"
import { wbSetBrowserOverlayObscured } from "./shared/browser/overlays.jsx"
import { ProjectColorSwatches } from "./features/shell/project-edit-parts.jsx"

var { useEffect: useCreateEffect, useState: useCreateState } = React;
var PROJECT_ICONS = ["spark", "briefcase", "rocket", "doc", "people", "code"];
var PROJECT_COLORS = ["#7c6cf0", "#3b82f6", "#22c08a", "#f5a623", "#ef4d57", "#a855f7"];

function T(key, params, fallback) {
  return workbenchServices.i18n().t(key, params, fallback);
}

function errorText(error) {
  try {
    var api = workbenchServices.api();
    if (api && typeof api.errorText === "function") return api.errorText(error);
  } catch (ignored) {}
  return String((error && error.message) || error || "");
}

function ProjectIcon({ name, size }) {
  var px = size || 17;
  var paths = {
    spark: <path d="M12 2.5 13.7 9 20 10.7 13.7 12.4 12 19l-1.7-6.6L4 10.7 10.3 9Z" />,
    briefcase: <><rect x="3" y="7.5" width="18" height="12" rx="2" /><path d="M8.5 7.5V6a2 2 0 0 1 2-2h3a2 2 0 0 1 2 2v1.5M3 12.5h18" /></>,
    rocket: <><path d="M5 15c-1.5 1.5-2 5-2 5s3.5-.5 5-2M9 11a9 9 0 0 1 9-9c1.5 0 2 .5 2 2a9 9 0 0 1-9 9M9 11l4 4" /></>,
    doc: <><path d="M6 3.5h7l5 5V20a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 6 20Z" /><path d="M13 3.5V9h5M9 13h6M9 16.5h6" /></>,
    people: <><circle cx="9" cy="8.5" r="3" /><path d="M3.5 19a5.5 5.5 0 0 1 11 0M16 6.2a3 3 0 0 1 0 5.6M20.5 19a5.5 5.5 0 0 0-3.5-5.1" /></>,
    code: <><path d="m8 8-4 4 4 4M16 8l4 4-4 4M13.5 6l-3 12" /></>,
  };
  return (
    <svg viewBox="0 0 24 24" width={px} height={px} fill={name === "spark" ? "currentColor" : "none"} stroke={name === "spark" ? "none" : "currentColor"} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {paths[name] || paths.spark}
    </svg>
  );
}

function CreateStepper({ step, canAdvance, busy, onStep }) {
  var items = [
    { idx: 0, key: "create.project.step.basic" },
    { idx: 1, key: "create.project.step.finish" },
  ];
  return (
    <div className="wb-create-steps" role="tablist" aria-label={T("create.project.title")}>
      {items.map(function (item) {
        var isCurrent = step === item.idx;
        var isDone = step > item.idx;
        var disabled = busy || (item.idx === 1 && !canAdvance);
        return (
          <button
            key={item.key}
            type="button"
            role="tab"
            aria-selected={isCurrent}
            disabled={disabled}
            className={"wb-create-step " + (isCurrent ? "current" : isDone ? "done" : "idle")}
            onClick={function () { if (!disabled) onStep(item.idx); }}
          >
            <span className="wb-create-step-dot">
              {isDone ? (
                <svg viewBox="0 0 16 16" width="11" height="11" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m3.5 8.5 3 3 6-6.5"/></svg>
              ) : (item.idx + 1)}
            </span>
            <span className="wb-create-step-label">{T(item.key)}</span>
          </button>
        );
      })}
    </div>
  );
}

function CreateBasicStep({
  name, setName, description, setDescription, icon, setIcon,
  color, setColor, workspacePath, setWorkspacePath,
  pickingPath, busy, onChooseWorkspace, onNext,
}) {
  return (
    <div className="wb-cp-form" style={{ "--cp-color": color }}>
      <section className="wb-cp-surface">
        <div className="wb-cp-field">
          <div className="wb-cp-label-row">
            <label className="wb-cp-label" htmlFor="wb-cp-name">
              {T("create.project.name")} <i className="wb-cp-req">*</i>
            </label>
            <span className="wb-cp-counter-inline">{name.length} / 50</span>
          </div>
          <input
            id="wb-cp-name"
            className="wb-cp-input"
            value={name}
            maxLength={50}
            autoFocus
            placeholder={T("create.project.namePlaceholder")}
            onChange={function (e) { setName(e.target.value); }}
            onKeyDown={function (e) { if (e.key === "Enter" && name.trim()) onNext(); }}
          />
        </div>

        <div className="wb-cp-field">
          <div className="wb-cp-label-row">
            <label className="wb-cp-label" htmlFor="wb-cp-desc">{T("create.project.description")}</label>
            <span className="wb-cp-counter-inline">{description.length} / 200</span>
          </div>
          <textarea
            id="wb-cp-desc"
            className="wb-cp-textarea"
            value={description}
            maxLength={200}
            rows={3}
            placeholder={T("create.project.descriptionPlaceholder")}
            onChange={function (e) { setDescription(e.target.value); }}
          />
        </div>

        <div className="wb-cp-appearance-row">
          <div className="wb-cp-field">
            <label className="wb-cp-label">{T("create.project.icon")}</label>
            <div className="wb-cp-icons">
              {PROJECT_ICONS.map(function (value) {
                var active = icon === value;
                return (
                  <button
                    type="button"
                    key={value}
                    aria-pressed={active}
                    className={"wb-cp-icon" + (active ? " active" : "")}
                    onClick={function () { setIcon(value); }}
                  >
                    <ProjectIcon name={value} size={16} />
                  </button>
                );
              })}
            </div>
          </div>

          <div className="wb-cp-field">
            <label className="wb-cp-label">{T("create.project.color")}</label>
            <ProjectColorSwatches color={color} onChange={setColor} t={T} />
          </div>
        </div>

        <div className="wb-cp-field">
          <label className="wb-cp-label" htmlFor="wb-cp-path">{T("create.project.workspacePath")}</label>
          <div className="wb-cp-path-row">
            <input
              id="wb-cp-path"
              className="wb-cp-input wb-cp-mono"
              value={workspacePath}
              placeholder={T("create.project.selectWorkspacePath")}
              onChange={function (e) { setWorkspacePath(e.target.value); }}
            />
            <button type="button" className="wb-cp-path-btn" disabled={busy || pickingPath} onClick={onChooseWorkspace}>
              {pickingPath ? T("common.loading") : T("create.project.choosePath")}
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}

function CreateConfirmStep({ name, description, icon, color, workspacePath }) {
  var displayPath = workspacePath.trim() || T("create.project.defaultWorkspace");
  return (
    <div className="wb-cp-finish" style={{ "--cp-color": color }}>
      <div className="wb-cp-preview-card">
        <div className="wb-cp-preview-head">
          <span className="wb-cp-finish-icon" aria-hidden="true">
            <ProjectIcon name={icon} size={24} />
          </span>
          <div className="wb-cp-preview-copy">
            <h3>{name}</h3>
            {description.trim() && <p className="wb-cp-finish-desc">{description.trim()}</p>}
          </div>
        </div>
        <div className="wb-cp-preview-rows">
          <div className="wb-cp-preview-row">
            <span>{T("create.project.workspacePath")}</span>
            <code className="wb-cp-mono">{displayPath}</code>
          </div>
          <div className="wb-cp-preview-row">
            <span>{T("create.project.color")}</span>
            <span className="wb-cp-color-readout">
              <i style={{ background: color }} />
              <code className="wb-cp-mono">{String(color || "").toUpperCase()}</code>
            </span>
          </div>
        </div>
      </div>
      <div className="wb-cp-finish-note">
        <span className="wb-cp-note-icon" aria-hidden="true">
          <ProjectIcon name="spark" size={14} />
        </span>
        <p className="wb-cp-finish-hint">{T("create.project.finishHint")}</p>
      </div>
    </div>
  );
}

async function pickCreateWorkspacePath() {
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

function WorkbenchNewProjectModal(props) {
  workbenchServices.i18n().use();
  var [step, setStep] = useCreateState(0);
  var [name, setName] = useCreateState("");
  var [description, setDescription] = useCreateState("");
  var [icon, setIcon] = useCreateState("spark");
  var [color, setColor] = useCreateState(PROJECT_COLORS[0]);
  var [workspacePath, setWorkspacePath] = useCreateState(props.defaultWorkspacePath || "");
  var [pickingPath, setPickingPath] = useCreateState(false);
  var [busy, setBusy] = useCreateState(false);
  var [error, setError] = useCreateState("");
  var trimmedName = name.trim();

  useCreateEffect(function () {
    wbSetBrowserOverlayObscured(1);
    var hasWin = typeof window !== "undefined" && typeof window.addEventListener === "function";
    function onKey(e) { if (e.key === "Escape" && !busy) props.onClose(); }
    if (hasWin) window.addEventListener("keydown", onKey);
    return function () {
      if (hasWin) window.removeEventListener("keydown", onKey);
      wbSetBrowserOverlayObscured(-1);
    };
  }, [busy, props.onClose]);

  function chooseWorkspace() {
    if (pickingPath || busy) return;
    setPickingPath(true);
    setError("");
    pickCreateWorkspacePath().then(function (result) {
      if (result && result.path) setWorkspacePath(result.path);
      else if (result && result.error) setError(result.error);
    }).catch(function (err) {
      setError(errorText(err));
    }).finally(function () { setPickingPath(false); });
  }

  function createProject() {
    if (!trimmedName || busy) return;
    setBusy(true);
    setError("");
    Promise.resolve(props.onCreate({
      name: trimmedName, description: description.trim(), icon: icon,
      color: color, workspacePath: workspacePath.trim() || undefined,
    })).catch(function (err) {
      setError(errorText(err));
      setBusy(false);
    });
  }

  return (
    <div className="wb-create-scrim" onMouseDown={function (e) { if (e.target === e.currentTarget && !busy) props.onClose(); }}>
      <div className="wb-create-modal wb-create-project" role="dialog" aria-modal="true" aria-label={T("create.project.title")}>
        <div className="wb-create-head">
          <div className="wb-create-head-main">
            <span className="wb-create-project-badge" style={{ "--cp-color": color }} aria-hidden="true">
              <ProjectIcon name={icon} size={16} />
            </span>
            <b>{T("create.project.title")}</b>
          </div>
          <div className="wb-create-head-right">
            <CreateStepper step={step} canAdvance={!!trimmedName} busy={busy} onStep={setStep} />
            <button type="button" className="wb-create-x" disabled={busy} onClick={props.onClose} title={T("common.close")} aria-label={T("common.close")}>
              <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="m6 6 12 12M18 6 6 18" /></svg>
            </button>
          </div>
        </div>
        <div className="wb-create-body">
          {step === 0 ? (
            <CreateBasicStep
              name={name} setName={setName} description={description} setDescription={setDescription}
              icon={icon} setIcon={setIcon} color={color} setColor={setColor}
              workspacePath={workspacePath} setWorkspacePath={setWorkspacePath}
              pickingPath={pickingPath} busy={busy} onChooseWorkspace={chooseWorkspace}
              onNext={function () { if (trimmedName) setStep(1); }}
            />
          ) : (
            <CreateConfirmStep name={trimmedName} description={description} icon={icon} color={color} workspacePath={workspacePath} />
          )}
        </div>
        <div className="wb-create-foot">
          <div className="wb-create-error-inline" role={error ? "alert" : undefined}>{error || ""}</div>
          <div className="wb-create-foot-actions">
            {step === 0 ? (
              <>
                <button type="button" className="wb-cp-ghost-btn" disabled={busy} onClick={props.onClose}>{T("common.cancel")}</button>
                <button type="button" className="wb-cp-primary-btn" disabled={!trimmedName} onClick={function () { setStep(1); }}>{T("common.next")}</button>
              </>
            ) : (
              <>
                <button type="button" className="wb-cp-ghost-btn" disabled={busy} onClick={function () { setStep(0); }}>{T("common.previous")}</button>
                <button type="button" className="wb-cp-primary-btn" disabled={busy} onClick={createProject}>{busy ? T("common.creating") : T("create.project.create")}</button>
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

window.CyreneUI.create = window.CyreneUI.register("create", {
  NewProjectModal: WorkbenchNewProjectModal,
});
