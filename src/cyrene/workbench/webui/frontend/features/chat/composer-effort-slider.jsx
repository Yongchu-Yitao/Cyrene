import { WBC_ICONS, wbcT } from "../../workbench-chat.jsx"
import { Disclosure } from "../settings/disclosure.jsx"

var { useEffect, useRef, useState } = React;

var WBC_MODEL_MENU_ICONS = {
  agent: (
    <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="4" y="7" width="16" height="12" rx="3" />
      <path d="M12 3v4M9 13h.01M15 13h.01" />
    </svg>
  ),
  model: (
    <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 3 4 7.5 12 12l8-4.5L12 3Z" />
      <path d="m4 12 8 4.5 8-4.5" />
      <path d="m4 16.5 8 4.5 8-4.5" />
    </svg>
  ),
  effort: (
    <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M13 2 4 14h7l-1 8 9-12h-7l1-8Z" />
    </svg>
  ),
  permission: (
    <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 3 5 6v6c0 5 3.5 8.5 7 9 3.5-.5 7-4 7-9V6l-7-3Z" />
    </svg>
  ),
};

var WBC_EFFORT_FIBERS = [
  { y: "28%", w: 14, del: 0 },
  { y: "68%", w: 18, del: 0.42 },
  { y: "46%", w: 12, del: 0.85 },
  { y: "22%", w: 16, del: 1.15 },
  { y: "74%", w: 13, del: 0.22 },
  { y: "52%", w: 20, del: 0.65 },
];

function wbcEffortStopLabel(effort) {
  return wbcT("settings.reasoningEffortValue." + effort, effort);
}

function wbcEffortLabelAnchors(efforts) {
  var count = efforts.length;
  if (count <= 4) {
    return efforts.map(function (id, index) { return { id: id, index: index, positioned: false }; });
  }
  var last = count - 1;
  var mediumIdx = efforts.indexOf("medium");
  var mid = mediumIdx > 0 && mediumIdx < last ? mediumIdx : Math.floor(last / 2);
  return [
    { id: efforts[0], index: 0, positioned: true, edge: "start" },
    { id: efforts[mid], index: mid, positioned: true, edge: "mid" },
    { id: efforts[last], index: last, positioned: true, edge: "end" },
  ];
}

function effortEnergyLevel(efforts, idx, isOff) {
  if (isOff) return 0;
  var hasOff = efforts[0] === "none";
  var activeCount = hasOff ? Math.max(1, efforts.length - 1) : efforts.length;
  if (activeCount === 1) return 1;
  var activeRank = hasOff ? idx : idx + 1;
  return 0.16 + ((activeRank - 1) / (activeCount - 1)) * 0.84;
}

function computeEffortMetrics(efforts, value) {
  var activeEffort = String(value || "").trim().toLowerCase();
  var idx = Math.max(0, efforts.indexOf(activeEffort));
  var maxIdx = Math.max(1, efforts.length - 1);
  var ratio = efforts.length === 1 ? 1 : idx / maxIdx;
  var currentId = efforts[idx];
  var isOff = currentId === "none";
  var isMax = !isOff && idx === efforts.length - 1;
  return { idx: idx, maxIdx: maxIdx, ratio: ratio, currentId: currentId, isOff: isOff, isMax: isMax, level: effortEnergyLevel(efforts, idx, isOff) };
}

function effortBlockStyle(m) {
  var active = !m.isOff;
  return {
    "--effort-level": m.level.toFixed(3),
    "--flow-dur": (4.8 - m.level * 3.35).toFixed(2) + "s",
    "--sheen-op": (active ? 0.24 + m.level * 0.72 : 0).toFixed(3),
    "--sheen-dur": (3.8 - m.level * 2.45).toFixed(2) + "s",
    "--fiber-op": (active ? 0.25 + m.level * 0.72 : 0).toFixed(3),
    "--halo-a": Math.round(m.level * 52) + "%",
    "--halo-r": (m.level * 6.5).toFixed(1) + "px",
    "--halo-dur": (2.8 - m.level * 1.45).toFixed(2) + "s",
    "--thumb-scale": (1 + (m.isMax ? 0.045 : m.level * 0.02)).toFixed(3),
    "--bolt-scale": (1.03 + m.level * 0.09).toFixed(3),
    "--bolt-dur": (2.2 - m.level * 1.05).toFixed(2) + "s",
  };
}

function effortBlockClass(m) {
  var parts = ["wbc-model-block", "wbc-effort-block"];
  if (m.isOff) parts.push("is-off");
  if (m.isMax) parts.push("is-max");
  if (!m.isOff && m.level >= 0.62) parts.push("is-dual", "is-pulsing");
  if (!m.isOff && m.level >= 0.48) parts.push("is-halo");
  return parts.join(" ");
}

function WbcEffortFibers(props) {
  var count = props.isOff ? 0 : Math.max(1, Math.round(props.level * WBC_EFFORT_FIBERS.length));
  var baseDur = 2.45 - props.level * 1.45;
  return (
    <div className="wbc-effort-fibers">
      {WBC_EFFORT_FIBERS.slice(0, count).map(function (fiber, index) {
        var dur = (baseDur + (index % 3) * 0.16).toFixed(2) + "s";
        var del = "-" + (fiber.del * baseDur).toFixed(2) + "s";
        return <span key={index} className="wbc-effort-fiber" style={{ top: fiber.y, width: fiber.w + "px", "--f-dur": dur, "--f-del": del }} />;
      })}
    </div>
  );
}

function WbcEffortSliderLabels(props) {
  var efforts = props.efforts;
  var anchors = wbcEffortLabelAnchors(efforts);
  return (
    <div className={"wbc-effort-slider-labels" + (efforts.length > 4 ? " is-anchored" : "")}>
      {anchors.map(function (anchor) {
        var isCurrent = anchor.index === props.idx;
        var midStyle = anchor.positioned && anchor.edge === "mid"
          ? { left: "calc(13px + (100% - 26px) * " + (anchor.index / props.maxIdx) + ")" }
          : undefined;
        return (
          <button
            key={anchor.id}
            type="button"
            className={(isCurrent ? "on" : "") + (anchor.edge ? " edge-" + anchor.edge : "")}
            style={midStyle}
            onClick={function () { if (props.onChange) props.onChange(anchor.id); }}
          >
            {wbcEffortStopLabel(anchor.id)}
          </button>
        );
      })}
    </div>
  );
}

function sliderBoostEfforts(baseEfforts, boostEnabled) {
  if (!boostEnabled || baseEfforts.indexOf("boost") >= 0) return baseEfforts;
  return baseEfforts.concat(["boost"]);
}

function sliderFillWidth(m, visualRatio, dragging) {
  if (m.isOff && (!dragging || visualRatio <= 0.001)) return "0px";
  if (visualRatio <= 0) return "26px";
  return "calc(13px + (100% - 26px) * " + visualRatio.toFixed(4) + " + 13px)";
}

function sliderNotchLeft(m, boostEnabled, count) {
  if (!boostEnabled || count < 2) return "";
  return "calc(13px + (100% - 26px) * " + ((m.maxIdx - 0.5) / m.maxIdx) + ")";
}

function sliderRatioFromPointer(element, clientX) {
  if (!element || typeof element.getBoundingClientRect !== "function") return null;
  var rect = element.getBoundingClientRect();
  var travel = rect.width - 26;
  if (travel <= 0) return 0;
  var raw = (clientX - rect.left - 13) / travel;
  return Math.max(0, Math.min(1, raw));
}

function nearestEffortAtRatio(efforts, ratio) {
  if (!efforts.length) return "";
  var maxIdx = Math.max(1, efforts.length - 1);
  var idx = Math.max(0, Math.min(efforts.length - 1, Math.round(ratio * maxIdx)));
  return efforts[idx] || "";
}

function resolveSliderActiveValue(props, boostEnabled, dragId) {
  if (dragId) return dragId;
  return boostEnabled && props.boostActive ? "boost" : props.value;
}

function computeSliderBoostView(props, dragState) {
  var baseEfforts = Array.isArray(props.efforts) ? props.efforts : [];
  if (!baseEfforts.length) return null;
  var boostEnabled = Boolean(props.boostEnabled);
  var efforts = sliderBoostEfforts(baseEfforts, boostEnabled);
  var activeValue = resolveSliderActiveValue(props, boostEnabled, dragState.id);
  var m = computeEffortMetrics(efforts, activeValue);
  var dragging = Boolean(dragState.dragging);
  var visualRatio = dragging && dragState.ratio != null ? dragState.ratio : m.ratio;
  var isBoost = boostEnabled && m.currentId === "boost";
  var maxNativeLabel = wbcEffortStopLabel(baseEfforts[baseEfforts.length - 1]);
  return {
    efforts: efforts,
    m: m,
    dragging: dragging,
    isBoost: isBoost,
    extToggleOpen: Boolean(boostEnabled && props.boostActive),
    fillWidth: sliderFillWidth(m, visualRatio, dragging),
    thumbLeft: "calc(13px + (100% - 26px) * " + visualRatio.toFixed(4) + ")",
    notchLeft: sliderNotchLeft(m, boostEnabled, efforts.length),
    labelText: isBoost ? ("Boost · " + maxNativeLabel + "+") : wbcEffortStopLabel(m.currentId),
  };
}

function emptyDragState() {
  return { dragging: false, ratio: null, id: "" };
}

function emptyPointerSession() {
  return { active: false, pointerId: null, startX: 0, moved: false, targetId: "", element: null };
}

function releaseSliderCapture(session) {
  if (session.element && session.pointerId != null && typeof session.element.releasePointerCapture === "function") {
    try { session.element.releasePointerCapture(session.pointerId); } catch (_err) {}
  }
}

function useEffortSliderDrag(efforts, commit) {
  var [dragState, setDragState] = useState(emptyDragState);
  var sessionRef = useRef(emptyPointerSession());
  var effortsRef = useRef(efforts);
  var commitRef = useRef(commit);
  effortsRef.current = efforts;
  commitRef.current = commit;

  function finishPointer(shouldCommit) {
    var session = sessionRef.current;
    if (!session.active) return;
    releaseSliderCapture(session);
    var finalId = session.targetId;
    sessionRef.current = emptyPointerSession();
    setDragState(emptyDragState());
    if (shouldCommit && finalId) commitRef.current(finalId);
  }

  useEffect(function () {
    function onWindowUp() { finishPointer(true); }
    function onWindowCancel() { finishPointer(false); }
    window.addEventListener("pointerup", onWindowUp);
    window.addEventListener("pointercancel", onWindowCancel);
    return function () {
      window.removeEventListener("pointerup", onWindowUp);
      window.removeEventListener("pointercancel", onWindowCancel);
      finishPointer(false);
    };
  }, []);

  function onPointerDown(event) {
    if (event.button != null && event.button !== 0) return;
    event.preventDefault();
    var el = event.currentTarget;
    if (el && typeof el.focus === "function") {
      try { el.focus({ preventScroll: true }); } catch (_err) { el.focus(); }
    }
    if (el && event.pointerId != null && typeof el.setPointerCapture === "function") {
      try { el.setPointerCapture(event.pointerId); } catch (_err) {}
    }
    var ratio = sliderRatioFromPointer(el, event.clientX);
    var targetId = ratio == null ? "" : nearestEffortAtRatio(effortsRef.current, ratio);
    sessionRef.current = {
      active: true,
      pointerId: event.pointerId != null ? event.pointerId : null,
      startX: Number(event.clientX) || 0,
      moved: false,
      targetId: targetId,
      element: el,
    };
    if (targetId) {
      setDragState({ dragging: false, ratio: null, id: targetId });
    }
  }

  function onPointerMove(event) {
    var session = sessionRef.current;
    if (!session.active) return;
    var ratio = sliderRatioFromPointer(session.element || event.currentTarget, event.clientX);
    if (ratio == null) return;
    if (!session.moved && Math.abs((Number(event.clientX) || 0) - session.startX) < 3) return;
    session.moved = true;
    var nextId = nearestEffortAtRatio(effortsRef.current, ratio);
    session.targetId = nextId;
    setDragState({ dragging: true, ratio: ratio, id: nextId });
  }

  function onRangeChange(next) {
    if (!next || sessionRef.current.active) return;
    commitRef.current(next);
  }

  return {
    dragState: dragState,
    onPointerDown: onPointerDown,
    onPointerMove: onPointerMove,
    onPointerUp: function () { finishPointer(true); },
    onPointerCancel: function () { finishPointer(false); },
    onRangeChange: onRangeChange,
  };
}

function WbcBoostExternalDisclosure(props) {
  if (!props.onChange) return null;
  var open = Boolean(props.open);
  return (
    <Disclosure open={open} className="wbc-boost-ext-disclosure">
      <div className="wbc-boost-ext-toggle-row">
        <span className="wbc-boost-ext-toggle-label">
          {wbcT("workbenchChat.boostAllowExternal", "启用外部助手")}
        </span>
        <button
          type="button"
          role="switch"
          aria-checked={Boolean(props.allowExternal)}
          aria-label={wbcT("workbenchChat.boostAllowExternal", "启用外部助手")}
          className={"wbc-boost-ext-switch" + (props.allowExternal ? " on" : "")}
          onClick={function () { props.onChange(!props.allowExternal); }}
        >
          <span className="wbc-boost-ext-knob" />
        </button>
      </div>
    </Disclosure>
  );
}

function sliderAssistantHint(props, isBoost) {
  var assistantSubtaskOnly = Boolean(props.assistantSubtaskOnly || (props.chat && props.chat.kind === "personal-assistant"));
  if (!assistantSubtaskOnly) return "";
  return isBoost
    ? wbcT("workbenchChat.reasoningEffortAssistantBoostHint", "Boost uses highest for assistant and subtasks")
    : wbcT("workbenchChat.reasoningEffortAssistantHint", "Assistant uses lowest; applies to new subtasks");
}

function WbcReasoningEffortSlider(props) {
  function handleSelect(nextId) {
    if (nextId === "boost") {
      if (!props.boostActive && props.onBoostChange) props.onBoostChange(true);
      return;
    }
    if (props.onChange && nextId !== props.value) {
      props.onChange(nextId);
      return;
    }
    if (props.boostActive && props.onBoostChange) props.onBoostChange(false);
  }

  var baseEfforts = Array.isArray(props.efforts) ? props.efforts : [];
  var allEfforts = sliderBoostEfforts(baseEfforts, Boolean(props.boostEnabled));
  var drag = useEffortSliderDrag(allEfforts, handleSelect);
  var view = computeSliderBoostView(props, drag.dragState);
  if (!view) return null;
  var { efforts, m, dragging, isBoost, extToggleOpen, fillWidth, thumbLeft, notchLeft, labelText } = view;
  var hintText = sliderAssistantHint(props, isBoost);

  return (
    <div className={effortBlockClass(m) + (isBoost ? " is-boost" : "") + (dragging ? " is-dragging" : "")} style={effortBlockStyle(m)}>
      <div className="wbc-model-block-head">
        <span className="wbc-model-block-title">
          <span className="wbc-effort-bolt">{WBC_MODEL_MENU_ICONS.effort}</span>
          <span>{wbcT("workbenchChat.reasoningEffort", "Reasoning effort")}</span>
        </span>
        <span className="wbc-effort-badge">
          <i className="wbc-effort-badge-dot" aria-hidden="true" />
          <span>{labelText}</span>
        </span>
      </div>
      <div className="wbc-effort-slider-wrap">
        <div className="wbc-effort-slider-track">
          <div className="wbc-effort-slider-fill" style={{ width: fillWidth }}>
            <div className="wbc-effort-sheen wbc-effort-sheen-1" />
            <div className="wbc-effort-sheen wbc-effort-sheen-2" />
            <WbcEffortFibers isOff={m.isOff} level={m.level} />
          </div>
          {notchLeft ? <span className="wbc-effort-boost-notch" style={{ left: notchLeft }} aria-hidden="true" /> : null}
          <div className="wbc-effort-slider-dots" aria-hidden="true">
            {efforts.map(function (effort, i) {
              return <i key={effort} className={i === m.idx ? "current" : (i < m.idx && !m.isOff ? "passed" : "")} />;
            })}
          </div>
        </div>
        <div className="wbc-effort-slider-thumb" style={{ left: thumbLeft }} aria-hidden="true" />
        <input
          type="range"
          className="wbc-effort-slider-input"
          min={0}
          max={efforts.length - 1}
          step={1}
          value={m.idx}
          aria-label={wbcT("workbenchChat.reasoningEffort", "Reasoning effort")}
          aria-valuetext={labelText}
          onPointerDown={drag.onPointerDown}
          onPointerMove={drag.onPointerMove}
          onPointerUp={drag.onPointerUp}
          onPointerCancel={drag.onPointerCancel}
          onChange={function (event) {
            drag.onRangeChange(efforts[Number(event.target.value)]);
          }}
        />
      </div>
      <WbcEffortSliderLabels efforts={efforts} idx={m.idx} maxIdx={m.maxIdx} onChange={handleSelect} />
      {hintText ? <div className="wbc-model-block-hint">{hintText}</div> : null}
      <WbcBoostExternalDisclosure
        open={extToggleOpen}
        allowExternal={props.boostAllowExternal}
        onChange={props.onBoostExternalChange}
      />
    </div>
  );
}

function WbcBoostOnlyControl(props) {
  if (!props.boostEnabled) return null;
  var active = Boolean(props.boostActive);
  return (
    <div className={"wbc-model-block wbc-effort-block" + (active ? " is-boost" : "")}>
      <div className="wbc-boost-ext-toggle-row is-standalone">
        <span className="wbc-model-block-title">
          <span className="wbc-effort-bolt">{WBC_MODEL_MENU_ICONS.effort}</span>
          <span>{wbcT("settings.reasoningEffortValue.boost", "Boost")}</span>
        </span>
        <button
          type="button"
          role="switch"
          aria-checked={active}
          aria-label="Boost"
          className={"wbc-boost-ext-switch" + (active ? " on" : "")}
          onClick={function () { if (props.onBoostChange) props.onBoostChange(!active); }}
        >
          <span className="wbc-boost-ext-knob" />
        </button>
      </div>
      <WbcBoostExternalDisclosure
        open={active}
        allowExternal={props.boostAllowExternal}
        onChange={props.onBoostExternalChange}
      />
    </div>
  );
}

function WbcPermissionModeControl(props) {
  if (props.agentDefined) {
    return (
      <div className="wbc-model-menu-row locked" aria-disabled="true">
        <span className="wbc-model-menu-key">
          <span className="wbc-model-key-ico">{WBC_MODEL_MENU_ICONS.permission}</span>
          <span>{wbcT("workbenchChat.permissionMode", "Permission mode")}</span>
        </span>
        <span className="wbc-model-menu-value">{wbcT("workbenchChat.permissionAgentManaged", "Managed by Agent")}</span>
        <span className="wbc-model-menu-chevron" aria-hidden="true">{WBC_ICONS.chevronRight}</span>
      </div>
    );
  }
  var modes = Array.isArray(props.modes) ? props.modes : [];
  var current = props.currentMode || modes[0] || { id: "", label: "", desc: "" };
  return (
    <div className="wbc-model-block wbc-perm-block">
      <div className="wbc-model-block-head">
        <span className="wbc-model-block-title">
          {WBC_MODEL_MENU_ICONS.permission}
          <span>{wbcT("workbenchChat.permissionMode", "Permission mode")}</span>
        </span>
      </div>
      <div className="wbc-model-seg" role="radiogroup" aria-label={wbcT("workbenchChat.permissionMode", "Permission mode")}>
        {modes.map(function (item) {
          var active = props.mode === item.id;
          return (
            <button
              key={item.id}
              type="button"
              role="menuitemradio"
              aria-checked={active}
              className={active ? "on" : ""}
              onClick={function () { if (props.onChange) props.onChange(item.id); }}
            >
              {item.label}
            </button>
          );
        })}
      </div>
      {current.desc ? <div className="wbc-model-block-hint">{current.desc}</div> : null}
    </div>
  );
}

function modelOptionMeta(item, agentManaged, describe) {
  var rawId = agentManaged ? item.value : (item.id || item.model);
  return {
    id: String(rawId || ""),
    label: item.name || item.model || item.value,
    desc: describe ? describe(item) : "",
  };
}

function WbcModelOptionButton(props) {
  var meta = modelOptionMeta(props.item, props.agentManaged, props.describe);
  var active = meta.id === props.activeId;
  var onClick = props.locked ? undefined : function () { props.onSelect(props.item, meta.id); };
  return (
    <button type="button" className={"wbc-model-opt" + (active ? " active" : "")} disabled={props.locked} aria-disabled={props.locked ? "true" : undefined} onClick={onClick}>
      <span className="wbc-popmenu-label">{meta.label}</span>
      {meta.desc ? <span className="wbc-popmenu-desc">{meta.desc}</span> : null}
      {active ? <span className="wbc-popmenu-check">{WBC_ICONS.check}</span> : null}
    </button>
  );
}

export { WBC_MODEL_MENU_ICONS, WbcBoostOnlyControl, WbcModelOptionButton, WbcReasoningEffortSlider, WbcPermissionModeControl }
