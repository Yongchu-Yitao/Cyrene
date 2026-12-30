import { workbenchServices } from "../../shared/runtime/services.jsx"
import { AnchoredPopoverPortal, useAnchoredPopover } from "../../shared/overlay/anchored-popover.jsx"
import {
  DEFAULT_MIN_DWELL_MS,
  DEFAULT_TOOL_TTL_MS,
  wbClassifySensorTool,
  wbLiveStatus,
} from "../../shared/runtime/live-status.jsx"

var { useEffect: useWbEffect, useRef: useWbRef, useState: useWbState } = React;

function WorkbenchSensorSvg({ kind, size }) {
  var dim = size || 14;
  if (kind === "screen") {
    return (
      <svg viewBox="0 0 24 24" width={dim} height={dim} fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <rect x="2.5" y="4" width="19" height="13" rx="2.5" />
        <path d="M8 21h8M12 17v4" />
        <circle cx="12" cy="10.5" r="2.2" fill="currentColor" stroke="none" />
      </svg>
    );
  }
  if (kind === "mic") {
    return (
      <svg viewBox="0 0 24 24" width={dim} height={dim} fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <rect x="9" y="2.5" width="6" height="11" rx="3" />
        <path d="M5 10.5a7 7 0 0 0 14 0M12 17.5V21" />
      </svg>
    );
  }
  if (kind === "location") {
    return (
      <svg viewBox="0 0 24 24" width={dim} height={dim} fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <polygon points="3 11 22 2 13 21 11 13 3 11" />
      </svg>
    );
  }
  if (kind === "camera") {
    return (
      <svg viewBox="0 0 24 24" width={dim} height={dim} fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M4 8.5A2.5 2.5 0 0 1 6.5 6H8l1.6-2h4.8L16 6h1.5A2.5 2.5 0 0 1 20 8.5v9A2.5 2.5 0 0 1 17.5 20h-11A2.5 2.5 0 0 1 4 17.5Z" />
        <circle cx="12" cy="13" r="3.2" />
      </svg>
    );
  }
  return (
    <svg viewBox="0 0 24 24" width={dim} height={dim} fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="8" />
      <circle cx="12" cy="12" r="2.5" fill="currentColor" stroke="none" />
    </svg>
  );
}

function applyMicEqualizerLevels(el, levels) {
  if (!el) return;
  var bars = el.children;
  if (!Array.isArray(levels) || !levels.length) {
    el.classList.remove("is-live-meter");
    for (var r = 0; r < bars.length; r += 1) {
      bars[r].style.transform = "";
      bars[r].style.opacity = "";
    }
    return;
  }
  el.classList.add("is-live-meter");
  for (var i = 0; i < bars.length; i += 1) {
    var v = Math.max(0, Math.min(1, Number(levels[i % levels.length]) || 0));
    bars[i].style.transform = "scaleY(" + (0.24 + v * 0.76).toFixed(3) + ")";
    bars[i].style.opacity = (0.58 + v * 0.42).toFixed(2);
  }
}

function isWorkbenchModalBackdropActive() {
  if (typeof document === "undefined") return false;
  return Boolean(
    document.hidden
    || (document.documentElement && document.documentElement.dataset.wbModalOpen === "true")
  );
}

function WorkbenchMicEqualizerPlaceholder() {
  return (
    <span className="workbench-status-mic-eq is-sizer" aria-hidden="true">
      <i /><i /><i /><i /><i />
    </span>
  );
}

function WorkbenchMicEqualizer() {
  var eqRef = useWbRef(null);
  useWbEffect(function () {
    if (typeof window === "undefined") return undefined;
    applyMicEqualizerLevels(eqRef.current, window.__cyreneMicLevels || null);
    function onLevels(event) {
      var levels = event && event.detail && event.detail.levels;
      if (levels && isWorkbenchModalBackdropActive()) return;
      applyMicEqualizerLevels(eqRef.current, levels);
    }
    window.addEventListener("cyrene:mic-levels", onLevels);
    return function () { window.removeEventListener("cyrene:mic-levels", onLevels); };
  }, []);
  return (
    <span ref={eqRef} className="workbench-status-mic-eq" aria-hidden="true">
      <i /><i /><i /><i /><i />
    </span>
  );
}

function WorkbenchStatusGlyph({ kind, compactEq, isSizer }) {
  var meta = wbLiveStatus.getKindMeta(kind);
  var style = { "--wb-sensor-color": meta.color };
  if (kind === "mic") {
    var eqNode = isSizer ? <WorkbenchMicEqualizerPlaceholder /> : <WorkbenchMicEqualizer />;
    return (
      <>
        <span className="workbench-status-glyph is-mic" style={style}>
          {compactEq ? eqNode : <WorkbenchSensorSvg kind="mic" size={14} />}
        </span>
        {!compactEq ? eqNode : null}
      </>
    );
  }
  return (
    <span className={"workbench-status-glyph is-" + kind} style={style}>
      <WorkbenchSensorSvg kind={kind} size={14} />
    </span>
  );
}

function wbStatusLabel(meta, keyProp, fallbackProp, t) {
  var key = meta && meta[keyProp];
  var fallback = meta && meta[fallbackProp] || "";
  return key ? t(key, fallback) : fallback;
}

function wbFormatStatusDuration(startedAt, nowMs) {
  var sec = Math.max(1, Math.floor((nowMs - (startedAt || nowMs)) / 1000));
  var mins = String(Math.floor(sec / 60)).padStart(2, "0");
  var secs = String(sec % 60).padStart(2, "0");
  return mins + ":" + secs;
}

function wbBroadcastLabel(activeKinds, t) {
  if (!activeKinds.length) return "";
  var leadMeta = wbLiveStatus.getKindMeta(activeKinds[0]);
  var base = wbStatusLabel(leadMeta, "broadcastKey", "broadcastFallback", t);
  if (activeKinds.length === 1) return base;
  return base + " · +" + (activeKinds.length - 1);
}

function wbIsSessionDoneEvent(type, data) {
  return type === "interrupted" || type === "error" || (type === "session_update" && String(data.status || "") === "idle");
}

function wbReadToolEventMeta(data) {
  var type = String(data.type || "");
  var sessionId = String(data.session_id || data.chat_id || "");
  var toolName = String(data.tool_name || data.name || data.tool || "");
  var callId = String(data.tool_call_id || data.toolCallId || (sessionId + ":" + toolName));
  var finished = type === "tool_call_finished" || (type === "tool_call" && String(data.status || "") !== "running");
  return { type: type, sessionId: sessionId, toolName: toolName, leaseId: "tool:" + callId, finished: finished };
}

function wbHandleSensorToolEvent(data, stopSessionRef) {
  var ev = wbReadToolEventMeta(data);
  if (wbIsSessionDoneEvent(ev.type, data)) {
    if (ev.sessionId) wbLiveStatus.releaseBySession(ev.sessionId);
    return;
  }
  if (["tool_call_started", "tool_call_progress", "tool_call_finished", "tool_call"].indexOf(ev.type) < 0) return;
  var classified = wbClassifySensorTool(ev.toolName, data);
  if (!classified) return;
  if (ev.finished) {
    if (!wbLiveStatus.release(ev.leaseId, false)) {
      wbLiveStatus.pulse({ id: ev.leaseId, kind: classified.kind, source: classified.source, detail: classified.detail, sessionId: ev.sessionId, minDwellMs: DEFAULT_MIN_DWELL_MS });
    }
    return;
  }
  var onStop = ev.sessionId ? function () { if (typeof stopSessionRef.current === "function") stopSessionRef.current(ev.sessionId); } : null;
  wbLiveStatus.acquire({ id: ev.leaseId, kind: classified.kind, source: classified.source, detail: classified.detail, sessionId: ev.sessionId, minDwellMs: DEFAULT_MIN_DWELL_MS, ttlMs: DEFAULT_TOOL_TTL_MS, onStop: onStop });
}

function useLiveStatusBridge(onStopSession) {
  var stopSessionRef = useWbRef(onStopSession);
  stopSessionRef.current = onStopSession;

  useWbEffect(function () {
    var events = workbenchServices.events();
    if (!events || typeof events.subscribe !== "function") return undefined;
    return events.subscribe(function (data) {
      if (data && typeof data === "object") wbHandleSensorToolEvent(data, stopSessionRef);
    });
  }, []);
}

function useLiveStatusBroadcast(snap, popoverOpen, t) {
  var [broadcastText, setBroadcastText] = useWbState("");
  var lastSeqRef = useWbRef(0);
  var timerRef = useWbRef(0);
  var activeKinds = snap && Array.isArray(snap.activeKinds) ? snap.activeKinds : [];
  var latest = snap && snap.latestEvent || { seq: 0, kind: "", action: "" };

  useWbEffect(function () {
    return function () { if (timerRef.current) clearTimeout(timerRef.current); };
  }, []);

  useWbEffect(function () {
    if (popoverOpen || !activeKinds.length) {
      if (timerRef.current) { clearTimeout(timerRef.current); timerRef.current = 0; }
      setBroadcastText("");
    }
  }, [popoverOpen, activeKinds.length]);

  useWbEffect(function () {
    if (!latest.seq || latest.seq === lastSeqRef.current) return;
    lastSeqRef.current = latest.seq;
    if (latest.action !== "acquire" || popoverOpen || !activeKinds.length) return;
    if (timerRef.current) clearTimeout(timerRef.current);
    setBroadcastText(wbBroadcastLabel(activeKinds, t));
    timerRef.current = setTimeout(function () {
      timerRef.current = 0;
      setBroadcastText("");
    }, 2400);
  }, [latest.seq, latest.action, popoverOpen, activeKinds.join(",")]);

  return broadcastText;
}

function WorkbenchStatusDropletIcons({ activeKinds, isBroadcast, isSizer }) {
  if (!activeKinds.length) return null;
  if (isBroadcast) {
    return (
      <span className="workbench-island-status-icons">
        <WorkbenchStatusGlyph kind={activeKinds[0]} compactEq={false} isSizer={isSizer} />
      </span>
    );
  }
  if (activeKinds.length === 1) {
    return (
      <span className="workbench-island-status-icons">
        <WorkbenchStatusGlyph kind={activeKinds[0]} compactEq={true} isSizer={isSizer} />
      </span>
    );
  }
  return (
    <span className="workbench-island-status-icons">
      {activeKinds.map(function (kind, idx) {
        return (
          <React.Fragment key={kind}>
            {idx > 0 ? <span className="workbench-island-status-dot-sep" aria-hidden="true" /> : null}
            <WorkbenchStatusGlyph kind={kind} compactEq={true} isSizer={isSizer} />
          </React.Fragment>
        );
      })}
    </span>
  );
}

function wbStatusBtnClass(split, compactSingle, isBroadcast, menuOpen) {
  return [
    "workbench-island-status-btn",
    split ? "is-split" : "",
    compactSingle ? "is-compact-single" : "",
    isBroadcast ? "is-broadcast" : "",
    menuOpen ? "active" : "",
  ].filter(Boolean).join(" ");
}

function wbStatusRootStyle(p, leadMeta) {
  var style = p.ready ? { width: p.statusWidth + "px", marginLeft: p.statusGap + "px" } : {};
  if (leadMeta) style["--wb-active-sensor-color"] = leadMeta.color;
  return Object.keys(style).length ? style : undefined;
}

function wbStatusRootClass(split, isBroadcast) {
  return "workbench-island-status-sat" + (split ? " is-split" : " is-merged") + (isBroadcast ? " is-broadcast" : "");
}

function wbStatusDropletMeta(p) {
  var kinds = p.activeKinds || [];
  var split = kinds.length > 0;
  var isBroadcast = split && !!p.broadcastText;
  var compactSingle = split && !isBroadcast && kinds.length === 1;
  var leadMeta = split ? wbLiveStatus.getKindMeta(kinds[0]) : null;
  return {
    split: split,
    isBroadcast: isBroadcast,
    rootCls: wbStatusRootClass(split, isBroadcast),
    bodyCls: split ? "workbench-island-status-body is-visible" : "workbench-island-status-body",
    btnCls: wbStatusBtnClass(split, compactSingle, isBroadcast, p.menuOpen),
    rootStyle: wbStatusRootStyle(p, leadMeta),
    ariaLabel: split ? wbBroadcastLabel(kinds, p.t) : p.t("liveStatus.title", "Active permissions"),
  };
}

function WorkbenchStatusDropletSatellite(p) {
  var m = wbStatusDropletMeta(p);
  return (
    <div className={m.rootCls} style={m.rootStyle} aria-hidden={!m.split}>
      <span className="workbench-island-sat-accent-ring" aria-hidden="true" />
      <div className={m.bodyCls}>
        <button
          type="button"
          data-workbench-topbar-item={m.split ? "live-status" : undefined}
          className={m.btnCls}
          tabIndex={m.split ? 0 : -1}
          aria-haspopup="dialog"
          aria-expanded={p.menuOpen}
          aria-label={m.ariaLabel}
          title={m.ariaLabel}
          onClick={p.onToggleMenu}
          onKeyDown={p.onKeyDown}
        >
          <WorkbenchStatusDropletIcons activeKinds={p.activeKinds} isBroadcast={m.isBroadcast} />
          {m.isBroadcast ? <span className="workbench-island-status-copy">{p.broadcastText}</span> : null}
        </button>
      </div>
      <div ref={p.statusMeasureRef} className="workbench-island-sat-sizer" aria-hidden="true">
        <div className="workbench-island-status-sizer-row">
          <span className={m.btnCls}>
            <WorkbenchStatusDropletIcons activeKinds={p.activeKinds} isBroadcast={m.isBroadcast} isSizer={true} />
            {m.isBroadcast ? <span className="workbench-island-status-copy is-sizer">{p.broadcastText}</span> : null}
          </span>
        </div>
      </div>
    </div>
  );
}

function WorkbenchStatusPopoverCard({ kind, entries, nowMs, onStopKind, t }) {
  var meta = wbLiveStatus.getKindMeta(kind);
  var primary = entries[0] || {};
  var earliest = entries.reduce(function (minTs, item) {
    return item.startedAt < minTs ? item.startedAt : minTs;
  }, primary.startedAt || nowMs);
  var title = wbStatusLabel(meta, "titleKey", "titleFallback", t);
  var stopLabel = wbStatusLabel(meta, "stopKey", "stopFallback", t);
  var defaultSource = wbStatusLabel(meta, "defaultSourceKey", "defaultSourceFallback", t);
  var sourceLine = primary.source && primary.detail && primary.detail !== primary.source
    ? primary.source + " · " + primary.detail
    : (primary.detail || primary.source || defaultSource);
  var hasStop = entries.some(function (item) { return typeof item.onStop === "function"; });

  return (
    <div className="workbench-status-card" style={{ "--wb-sensor-color": meta.color }}>
      <span className="workbench-status-card-icon" aria-hidden="true">
        <WorkbenchSensorSvg kind={kind} size={15} />
      </span>
      <span className="workbench-status-card-main">
        <span className="workbench-status-card-top">
          <b>{title}</b>
          <span className="workbench-status-live-dot" aria-hidden="true" />
          <time>{wbFormatStatusDuration(earliest, nowMs)}</time>
        </span>
        <span className="workbench-status-card-source">{sourceLine}</span>
      </span>
      <button type="button" className="workbench-status-stop-btn" onClick={function () { onStopKind(kind); }}>
        {hasStop ? stopLabel : t("liveStatus.dismiss", "Dismiss")}
      </button>
    </div>
  );
}

function WorkbenchStatusPopoverPortal({ menu, snap, onStopKind, onStopAll, onSettings, onClose, t }) {
  var [nowMs, setNowMs] = useWbState(function () { return Date.now(); });

  useWbEffect(function () {
    if (!menu) return undefined;
    setNowMs(Date.now());
    var tick = setInterval(function () { setNowMs(Date.now()); }, 1000);
    return function () { clearInterval(tick); };
  }, [!!menu]);

  var activeKinds = snap && Array.isArray(snap.activeKinds) ? snap.activeKinds : [];
  var byKind = snap && snap.byKind || {};

  return (
    <AnchoredPopoverPortal
      menu={menu}
      onClose={onClose}
      portalClassName="workbench-status-popover-portal"
      dialogClassName="workbench-status-popover"
      ariaLabel={t("liveStatus.title", "Active permissions")}
      defaultOriginX={166}
    >
      <div className="workbench-status-pop-head">
        <div className="workbench-status-pop-head-left">
          <b>{t("liveStatus.title", "Active permissions")}</b>
          <span className="workbench-status-pop-count">{t("liveStatus.activeCount", { count: activeKinds.length }, "{count} active")}</span>
        </div>
        {activeKinds.length ? (
          <button type="button" className="workbench-status-stop-all" onClick={onStopAll}>
            {t("liveStatus.stopAll", "Stop all")}
          </button>
        ) : null}
      </div>
      <div className="workbench-status-pop-list">
        {activeKinds.map(function (kind) {
          return <WorkbenchStatusPopoverCard key={kind} kind={kind} entries={byKind[kind] || []} nowMs={nowMs} onStopKind={onStopKind} t={t} />;
        })}
      </div>
      <div className="workbench-status-pop-foot">
        <span>{t("liveStatus.localControlHint", "All sensitive access is controlled locally")}</span>
      </div>
    </AnchoredPopoverPortal>
  );
}

function useIslandStatusController({ onStopSession, onSettings, t }) {
  var [snap, setSnap] = useWbState(function () { return wbLiveStatus.snapshot(); });
  var pop = useAnchoredPopover({ width: 332, align: "center", originPad: 20 });
  var broadcastText = useLiveStatusBroadcast(snap, pop.isOpen, t);

  useLiveStatusBridge(onStopSession);

  useWbEffect(function () {
    setSnap(wbLiveStatus.snapshot());
    return wbLiveStatus.subscribe(setSnap);
  }, []);

  useWbEffect(function () {
    if (pop.isOpen && (!snap.activeKinds || !snap.activeKinds.length)) pop.close();
  }, [pop.isOpen, snap.activeKinds.length]);

  function toggle(event) {
    event.preventDefault();
    event.stopPropagation();
    if (pop.isOpen) { pop.close(); return; }
    if (!snap.activeKinds || !snap.activeKinds.length) return;
    pop.open(event.currentTarget);
  }

  function stopKind(kind) { wbLiveStatus.stopKind(kind); }
  function stopAll() { wbLiveStatus.stopAll(); pop.close(); }
  function openSettings() { pop.close(); if (onSettings) onSettings(); }

  return {
    snap: snap,
    activeKinds: snap.activeKinds || [],
    menu: pop.menu,
    isOpen: pop.isOpen,
    broadcastText: broadcastText,
    toggle: toggle,
    close: pop.close,
    stopKind: stopKind,
    stopAll: stopAll,
    openSettings: openSettings,
  };
}

export {
  WorkbenchStatusDropletSatellite,
  WorkbenchStatusPopoverPortal,
  useIslandStatusController,
};
