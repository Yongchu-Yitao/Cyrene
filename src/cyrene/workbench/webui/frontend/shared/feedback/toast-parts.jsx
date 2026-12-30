// Toast record builder and renderer extracted from feedback/service.jsx.

import { feedbackCloseIcon, feedbackToastIcon } from "./icons.jsx"

function toastText(val) {
  return val == null ? "" : String(val);
}

function clampToastProgress(raw) {
  if (typeof raw !== "number" || !Number.isFinite(raw)) return null;
  return Math.max(0, Math.min(1, raw));
}

function buildToastRecord(id, message, type, options) {
  var opts = options || {};
  var kind = type || "info";
  var defaultDur = kind === "error" ? 6000 : 3200;
  return {
    id: id,
    key: toastText(opts.key),
    title: toastText(opts.title),
    body: toastText(opts.body),
    message: toastText(message),
    type: kind,
    duration: opts.duration != null ? opts.duration : defaultDur,
    progress: clampToastProgress(opts.progress),
    actions: Array.isArray(opts.actions) ? opts.actions.slice(0, 3) : [],
    notification: opts.notification || null,
    actionLabel: toastText(opts.actionLabel),
    onAction: typeof opts.onAction === "function" ? opts.onAction : null,
  };
}

function invokeToastCallback(toast, fn, dismissToast) {
  if (!toast || typeof fn !== "function") return;
  dismissToast(toast.id);
  try {
    var result = fn();
    if (result && typeof result.catch === "function") {
      result.catch(function (error) { console.error("Cyrene: toast action failed", error); });
    }
  } catch (error) {
    console.error("Cyrene: toast action failed", error);
  }
}

function ToastItemActions({ toast, dismissToast }) {
  var hasMulti = Array.isArray(toast.actions) && toast.actions.length > 0;
  if (hasMulti) {
    return (
      <span className="workbench-toast-actions">
        {toast.actions.map(function (action, idx) {
          var cls = "workbench-toast-action" + (action.tone === "primary" ? " is-primary" : (action.tone === "danger" ? " is-danger" : ""));
          return (
            <button key={action.id || idx} type="button" className={cls} onClick={function () { invokeToastCallback(toast, action.onClick, dismissToast); }}>
              {action.label}
            </button>
          );
        })}
      </span>
    );
  }
  if (!toast.actionLabel || !toast.onAction) return null;
  return (
    <button type="button" className="workbench-toast-action" onClick={function () { invokeToastCallback(toast, toast.onAction, dismissToast); }}>
      {toast.actionLabel}
    </button>
  );
}

function FeedbackToastList({ items, dismissToast, closeLabel }) {
  if (!items.length) return null;
  return (
    <div className="workbench-toast-host" aria-live="polite">
      {items.map(function (toast) {
        var hasMulti = Array.isArray(toast.actions) && toast.actions.length > 0;
        var hasSplitCopy = Boolean(toast.title && toast.body);
        return (
          <div key={toast.id} className={"workbench-toast is-" + toast.type + (hasMulti ? " has-actions" : "")} role="status">
            <span className="workbench-toast-icon" aria-hidden="true">{feedbackToastIcon(toast.type)}</span>
            <span className="workbench-toast-msg">
              {hasSplitCopy ? (
                <>
                  <strong className="workbench-toast-title">{toast.title}</strong>
                  <span className="workbench-toast-body">{toast.body}</span>
                </>
              ) : toast.message}
              {toast.progress != null ? (
                <span className="workbench-toast-progress" aria-hidden="true">
                  <span className="workbench-toast-progress-bar" style={{ width: Math.round(toast.progress * 100) + "%" }} />
                </span>
              ) : null}
            </span>
            <ToastItemActions toast={toast} dismissToast={dismissToast} />
            <button type="button" className="workbench-toast-close" onClick={function () { dismissToast(toast.id); }} aria-label={closeLabel}>{feedbackCloseIcon(13)}</button>
          </div>
        );
      })}
    </div>
  );
}

export { FeedbackToastList, buildToastRecord }
