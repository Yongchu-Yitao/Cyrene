import { feedbackConfirmIcon } from "./icons.jsx"
import { WbModalHeader } from "./modal-parts.jsx"
import { FeedbackToastList, buildToastRecord } from "./toast-parts.jsx"

// Shared non-blocking feedback service for Workbench and Quick Chat.
// Imperative callers and the React host use the same queue and lifecycle.
(function (root) {
  "use strict";

  var platform = root.CyreneUI;
  if (!platform) throw new Error("CyreneUI platform registry must load first");
  var useState = React.useState;
  var useEffect = React.useEffect;

  function text(key, fallback) {
    if (platform.i18n && typeof platform.i18n.t === "function") {
      var translated = platform.i18n.t(key, null, fallback);
      if (translated && translated !== key) return translated;
    }
    return fallback || key;
  }

  var toasts = [];
  var confirms = [];
  var listeners = [];
  var sequence = 0;
  var toastTimers = Object.create(null);

  function emit() {
    listeners.slice().forEach(function (listener) {
      try {
        listener();
      } catch (error) {
        console.error("Cyrene: feedback subscriber failed", error);
      }
    });
  }

  function subscribe(listener) {
    listeners.push(listener);
    return function unsubscribe() {
      listeners = listeners.filter(function (item) { return item !== listener; });
    };
  }

  function dismissToast(id) {
    if (toastTimers[id]) {
      window.clearTimeout(toastTimers[id]);
      delete toastTimers[id];
    }
    var next = toasts.filter(function (toast) { return toast.id !== id; });
    if (next.length !== toasts.length) {
      toasts = next;
      emit();
    }
  }

  function showToast(message, type, options) {
    var opts = options || {};
    if (type === "error" && typeof opts.onAction !== "function" && !(Array.isArray(opts.actions) && opts.actions.length)) {
      opts = Object.assign({}, opts, { actionLabel: text("doctor.title", "Cyrene Doctor"), onAction: function () {
        root.dispatchEvent(new CustomEvent("cyrene:diagnose-error"));
      } });
    }
    var toastKey = opts.key == null ? "" : String(opts.key);
    var existing = toastKey ? toasts.find(function (toast) { return toast.key === toastKey; }) : null;
    var id = existing ? existing.id : ++sequence;
    var nextToast = buildToastRecord(id, message, type, opts);
    if (toastTimers[id]) { window.clearTimeout(toastTimers[id]); delete toastTimers[id]; }
    toasts = existing
      ? toasts.map(function (toast) { return toast.id === id ? nextToast : toast; })
      : toasts.concat([nextToast]);
    emit();
    if (nextToast.duration > 0) {
      toastTimers[id] = window.setTimeout(function () { delete toastTimers[id]; dismissToast(id); }, nextToast.duration);
    }
    return id;
  }

  function confirmModal(options) {
    var opts = typeof options === "string" ? { body: options } : (options || {});
    return new Promise(function (resolve) {
      confirms = confirms.concat([{
        id: ++sequence,
        title: opts.title || "",
        body: opts.body || "",
        confirmLabel: opts.confirmLabel || "",
        cancelLabel: opts.cancelLabel || "",
        danger: !!opts.danger,
        resolve: resolve,
      }]);
      emit();
    });
  }

  function resolveConfirm(id, value) {
    var selected = null;
    confirms = confirms.filter(function (item) {
      if (item.id === id) {
        selected = item;
        return false;
      }
      return true;
    });
    if (selected) {
      emit();
      selected.resolve(value);
    }
  }

  function dispose() {
    Object.keys(toastTimers).forEach(function (id) {
      window.clearTimeout(toastTimers[id]);
      delete toastTimers[id];
    });
    var pending = confirms.slice();
    toasts = [];
    confirms = [];
    listeners = [];
    pending.forEach(function (item) {
      item.resolve(false);
    });
  }

  function ToastList({ items }) {
    return <FeedbackToastList items={items} dismissToast={dismissToast} closeLabel={text("common.close", "Close")} />;
  }

  function ConfirmDialog({ active }) {
    if (!active) return null;
    var titleText = active.title || text("common.confirm", "Confirm");
    return (
      <div className="workbench-confirm-scrim" onMouseDown={function (event) { if (event.target === event.currentTarget) resolveConfirm(active.id, false); }}>
        <div
          className={"workbench-confirm-modal" + (active.danger ? " is-danger" : "")}
          role="alertdialog"
          aria-modal="true"
          aria-labelledby={active.title ? "workbench-confirm-title-" + active.id : undefined}
          aria-describedby={"workbench-confirm-body-" + active.id}
        >
          <WbModalHeader
            titleId={active.title ? "workbench-confirm-title-" + active.id : undefined}
            title={titleText}
            tone={active.danger ? "danger" : "accent"}
            icon={feedbackConfirmIcon(active.danger)}
            closeLabel={text("common.close", "Close")}
            onClose={function () { resolveConfirm(active.id, false); }}
          />
          <div id={"workbench-confirm-body-" + active.id} className="workbench-confirm-body">{active.body}</div>
          <div className="wb-modal-foot">
            <button type="button" className="wb-btn ghost" onClick={function () { resolveConfirm(active.id, false); }}>{active.cancelLabel || text("common.cancel", "Cancel")}</button>
            <button type="button" className={"wb-btn " + (active.danger ? "danger" : "primary")} autoFocus onClick={function () { resolveConfirm(active.id, true); }}>{active.confirmLabel || text("common.confirm", "Confirm")}</button>
          </div>
        </div>
      </div>
    );
  }

  function FeedbackHost() {
    var state = useState(0);
    var setTick = state[1];
    useEffect(function () {
      return subscribe(function () {
        setTick(function (value) { return (value + 1) % 1000000; });
      });
    }, []);
    var snapshot = service.snapshot();
    var active = snapshot.confirms.length ? snapshot.confirms[0] : null;
    var toastOverlayActive = snapshot.toasts.length > 0;

    // Electron WebContentsView is always above renderer DOM. While a toast is
    // visible in the lower-right corner, reuse the shared browser-overlay
    // coordinator: it captures the current page into the renderer before
    // hiding the native layer, so the notification can sit over the browser
    // content without exposing a white placeholder.
    useEffect(function () {
      if (!toastOverlayActive) return undefined;
      var overlays;
      try { overlays = platform.require("browser-overlays"); } catch (error) {}
      if (!overlays || typeof overlays.adjust !== "function") return undefined;
      overlays.adjust(1);
      return function () { overlays.adjust(-1); };
    }, [toastOverlayActive]);

    useEffect(function () {
      if (!active) return undefined;
      var rootEl = typeof document !== "undefined" ? document.documentElement : null;
      if (rootEl) rootEl.dataset.wbModalOpen = "true";
      var overlays;
      try { overlays = platform.require("browser-overlays"); } catch (error) {}
      if (overlays && typeof overlays.adjust === "function") overlays.adjust(1);
      return function () {
        if (rootEl) delete rootEl.dataset.wbModalOpen;
        if (overlays && typeof overlays.adjust === "function") overlays.adjust(-1);
      };
    }, [active ? active.id : 0]);

    useEffect(function () {
      if (!active) return undefined;
      function onKey(event) {
        if (event.key !== "Escape" && event.key !== "Enter") return;
        event.preventDefault();
        event.stopImmediatePropagation();
        resolveConfirm(active.id, event.key === "Enter");
      }
      document.addEventListener("keydown", onKey, true);
      return function () { document.removeEventListener("keydown", onKey, true); };
    }, [active ? active.id : 0]);

    return (
      <>
        <ToastList items={snapshot.toasts} />
        <ConfirmDialog active={active} />
      </>
    );
  }

  var service = {
    Host: FeedbackHost,
    subscribe: subscribe,
    snapshot: function () {
      return { toasts: toasts, confirms: confirms };
    },
    showToast: showToast,
    dismissToast: dismissToast,
    confirmModal: confirmModal,
    resolveConfirm: resolveConfirm,
    dispose: dispose,
  };
  platform.feedback = platform.register("feedback", service);
  root.addEventListener("beforeunload", dispose, { once: true });
})(window);
