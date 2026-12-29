import { useWbcEffect, useWbcRef, useWbcState, wbcT } from "./core.jsx"
import { WBC_ICONS } from "./icons.jsx"
import { WBC_SIDE_TAB_ICONS, wbcAttachmentVisualKind, wbcFileViewKind, wbcFriendlyModelName } from "./capabilities.jsx"
import { wbcContextRingColors, wbcContextRingMetrics } from "./context-indicator.mjs"

var WBC_SIDE_TAB_TONES = {
  overview: "accent",
  goal: "pink",
  plan: "green",
  context: "cyan",
  files: "blue",
  artifacts: "violet",
  changes: "amber",
  branches: "violet",
  viewer: "blue",
  map: "green",
  terminal: "green",
  "side-chats": "accent",
};

var WBC_MAP_ITEM_ICONS = {
  pin: <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 21s-6.5-5.6-6.5-11A6.5 6.5 0 0 1 18.5 10c0 5.4-6.5 11-6.5 11Z"/><circle cx="12" cy="10" r="2.2"/></svg>,
  route: <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><circle cx="6" cy="18" r="2.5"/><circle cx="18" cy="6" r="2.5"/><path d="M8.5 18H13a3 3 0 0 0 0-6h-2a3 3 0 0 1 0-6h4.5"/></svg>,
};

function useWbcAnimatedPresence(open, closeDuration) {
  var duration = Number(closeDuration) > 0 ? Number(closeDuration) : 170;
  var [mounted, setMounted] = useWbcState(Boolean(open));

  useWbcEffect(function () {
    if (open) {
      setMounted(true);
      return undefined;
    }
    if (!mounted) return undefined;
    var timer = window.setTimeout(function () { setMounted(false); }, duration);
    return function () { window.clearTimeout(timer); };
  }, [open, mounted, duration]);

  return { mounted: Boolean(open) || mounted, closing: !open && mounted };
}

function WbcAnimatedPanelLayer({ open, className, closeDuration, panelRef, role, ariaLabel, children }) {
  var presence = useWbcAnimatedPresence(open, closeDuration || 170);
  var snapshotRef = useWbcRef(children);
  if (open) snapshotRef.current = children;
  if (!presence.mounted) return null;
  var cls = String(className || "") + (presence.closing ? " is-closing" : "");
  return (
    <div
      ref={panelRef}
      className={cls.trim()}
      role={open ? role : undefined}
      aria-label={open ? ariaLabel : undefined}
      aria-hidden={presence.closing ? "true" : undefined}
    >
      {snapshotRef.current}
    </div>
  );
}

function wbcExecCopyFallback(value) {
  if (typeof document === "undefined") return false;
  var input = document.createElement("textarea");
  input.value = value;
  input.setAttribute("readonly", "");
  input.style.position = "fixed";
  input.style.top = "-9999px";
  input.style.opacity = "0";
  document.body.appendChild(input);
  input.focus();
  input.select();
  var ok = false;
  try {
    ok = document.execCommand("copy") !== false;
  } catch (e) {
    ok = false;
  }
  document.body.removeChild(input);
  return ok;
}

async function wbcWriteClipboardText(text) {
  var value = String(text || "");
  if (!value) return false;
  var desktopBridge = typeof window !== "undefined" ? window.cyrene : null;
  if (desktopBridge && typeof desktopBridge.writeClipboardText === "function") {
    try {
      var nativeOk = await desktopBridge.writeClipboardText(value);
      if (nativeOk !== false) return true;
    } catch (e) {}
  }
  var webClipboard = typeof navigator !== "undefined" ? navigator.clipboard : null;
  if (webClipboard && typeof webClipboard.writeText === "function") {
    try {
      await webClipboard.writeText(value);
      return true;
    } catch (e) {}
  }
  return wbcExecCopyFallback(value);
}

function WbcCopyableId({ value }) {
  var [copied, setCopied] = useWbcState(false);
  var timerRef = useWbcRef(null);
  var text = String(value || "").trim();

  useWbcEffect(function () {
    return function () { if (timerRef.current) window.clearTimeout(timerRef.current); };
  }, []);

  if (!text) return <b className="wbc-kv-mono">—</b>;
  function copy(event) {
    if (event && event.stopPropagation) event.stopPropagation();
    wbcWriteClipboardText(text).then(function (ok) {
      if (!ok) return;
      setCopied(true);
      if (timerRef.current) window.clearTimeout(timerRef.current);
      timerRef.current = window.setTimeout(function () { setCopied(false); }, 1600);
    });
  }
  var copiedLabel = wbcT("workbenchChat.copied", "Copied");
  var copyTitle = wbcT("workbenchChat.copySessionId", "Copy session ID");
  var view = copied
    ? { cls: "wbc-overview-copy-id is-copied", title: copiedLabel, aria: copiedLabel, textCls: "wbc-overview-copy-status", text: copiedLabel, icon: WBC_ICONS.check }
    : { cls: "wbc-overview-copy-id", title: copyTitle, aria: copyTitle + ": " + text, textCls: "wbc-kv-mono", text: text, icon: WBC_ICONS.copy };
  return (
    <button type="button" className={view.cls} title={view.title} aria-label={view.aria} onClick={copy}>
      <span className={view.textCls}>{view.text}</span>
      <span className="wbc-overview-copy-icon" aria-hidden="true">{view.icon}</span>
    </button>
  );
}

function WbcSideSplitDock({ items, onOpen }) {
  var list = Array.isArray(items) ? items : [];
  if (!list.length) return null;
  return (
    <div className="wbc-side-split-dock" role="group" aria-label={wbcT("workbenchChat.splitDockTitle", "Open in split")}>
      <div className="wbc-side-split-dock-head">
        <span>{wbcT("workbenchChat.splitDockTitle", "Open in split")}</span>
        <span className="wbc-side-split-dock-arrow" aria-hidden="true">{WBC_ICONS.openExternal}</span>
      </div>
      <div className="wbc-side-split-dock-row">
        {list.map(function (item) {
          return (
            <button
              type="button"
              key={item.id}
              className="wbc-side-split-dock-btn"
              onClick={function () { if (onOpen) onOpen(item); }}
            >
              <span className="wbc-side-split-dock-ico" aria-hidden="true">{WBC_SIDE_TAB_ICONS[item.id] || WBC_ICONS.layers}</span>
              <span className="wbc-side-split-dock-label">{item.label}</span>
              {item.meta ? <span className="wbc-side-split-dock-count">{item.meta}</span> : null}
            </button>
          );
        })}
      </div>
    </div>
  );
}

function wbcContextUsageState(data) {
  var segments = Array.isArray(data.segments) ? data.segments : [];
  var segTotal = segments.reduce(function (sum, seg) { return sum + Number(seg.tokens || 0); }, 0);
  var used = Number(data.ctxUsed || 0);
  var limit = Number(data.ctxLimit || 0);
  var ratio = (typeof data.ratio === "number") ? data.ratio : (limit > 0 ? used / limit : 0);
  var triggerRatio = Number(data.compactTriggerRatio) || 0.6;
  var fillLevel = ratio >= triggerRatio ? "high" : (ratio >= triggerRatio * 0.66 ? "mid" : "low");
  var colors = wbcContextRingColors({
    contextRatio: ratio,
    compactTriggerRatio: triggerRatio,
    hasContextLimit: limit > 0,
  });
  return {
    segments: segments,
    segTotal: segTotal,
    used: used,
    limit: limit,
    ratio: ratio,
    triggerPct: Math.round(triggerRatio * 100),
    fillLevel: fillLevel,
    barColor: colors.context,
    compaction: data.compaction || {},
  };
}

function wbcCacheBarColor(hit, miss) {
  var total = Number(hit || 0) + Number(miss || 0);
  var ratio = total > 0 ? Number(hit || 0) / total : 0;
  return wbcContextRingColors({ cacheRatio: ratio, hasCacheUsage: total > 0 }).cache;
}

function wbcSideOverviewMeta(runtime, liveMetrics) {
  var raw = String((runtime && runtime.activeModel) || (liveMetrics && liveMetrics.model) || "").trim();
  if (!raw) return null;
  return { content: wbcFriendlyModelName(raw), tone: "mono" };
}

function wbcSideContextMeta(liveMetrics, runtime) {
  var metrics = wbcContextRingMetrics(liveMetrics, null, runtime && runtime.contextUsage);
  if (!metrics.hasContextLimit || metrics.contextUsed <= 0) return null;
  var pct = metrics.contextRatio * 100 < 1
    ? "<1%"
    : Math.round(metrics.contextRatio * 100) + "%";
  var color = wbcContextRingColors(metrics).context;
  return {
    content: <span className="wbc-side-context-pct" style={{ color: color }}>{pct}</span>,
    tone: "",
  };
}

function wbcSideChangesMeta(conversationChanges) {
  var payload = conversationChanges && conversationChanges.payload;
  if (!payload) return null;
  var add = Number(payload.additions || 0);
  var del = Number(payload.deletions || 0);
  if (add > 0 || del > 0) {
    return {
      content: <span className="wbc-side-meta-diff"><i>+{add}</i><em>-{del}</em></span>,
      tone: "mono",
    };
  }
  var count = Number(payload.fileCount || 0);
  return count > 0 ? { content: String(count), tone: "" } : null;
}

function wbcSidePlanMeta(pendingPlan) {
  var steps = pendingPlan && Array.isArray(pendingPlan.steps) ? pendingPlan.steps : [];
  if (!steps.length) return "";
  var done = steps.filter(function (step) { return step.status === "completed"; }).length;
  return done + "/" + steps.length;
}

function wbcSideCountMeta(list) {
  return Array.isArray(list) && list.length ? String(list.length) : "";
}

function wbcMetaPart(entry, field) {
  return entry ? (entry[field] || "") : "";
}

function wbcSideFileCounts(fileItems, artifactItems) {
  var files = Array.isArray(fileItems) ? fileItems : [];
  var artifacts = Array.isArray(artifactItems) ? artifactItems : [];
  var hasFiles = files.length > 0;
  return {
    files: hasFiles ? String(fileItems.length) : "",
    artifacts: artifactItems.length ? String(artifactItems.length) : "",
  };
}

function wbcSideMetaSummary(input) {
  var overviewMeta = wbcSideOverviewMeta(input.runtime, input.liveMetrics);
  var contextMeta = wbcSideContextMeta(input.liveMetrics, input.runtime);
  var changesMeta = wbcSideChangesMeta(input.conversationChanges);
  var fileCounts = wbcSideFileCounts(input.fileItems || [], input.artifactItems || []);
  var goalAttempt = Number(input.activeGoal ? input.activeGoal.attempt : 0);
  var meta = {
    overview: wbcMetaPart(overviewMeta, "content"),
    context: wbcMetaPart(contextMeta, "content"),
    changes: wbcMetaPart(changesMeta, "content"),
    goal: goalAttempt > 0 ? String(goalAttempt) : "",
    plan: wbcSidePlanMeta(input.pendingPlan),
    subagents: wbcSideCountMeta(input.subagentData ? input.subagentData.agents : null),
    files: fileCounts.files,
    artifacts: fileCounts.artifacts,
    viewer: wbcSideCountMeta(input.viewerItems),
    browser: wbcSideCountMeta(input.browserPanelState ? input.browserPanelState.tabs : null),
    terminal: wbcSideCountMeta(input.conversationTerminals),
    "side-chats": wbcSideCountMeta(input.sideChats),
  };
  var tone = {
    overview: wbcMetaPart(overviewMeta, "tone"),
    context: wbcMetaPart(contextMeta, "tone"),
    changes: wbcMetaPart(changesMeta, "tone"),
    plan: "ok",
    terminal: "ok",
  };
  return { meta: meta, tone: tone };
}

function wbcJoinFlag(base, condition, suffix) {
  return condition ? base + suffix : base;
}

function wbcAccordionSectionClasses(props) {
  return {
    iconClass: wbcJoinFlag("wbc-side-accordion-icon", props.iconTone, " is-tone-" + props.iconTone),
    metaClass: wbcJoinFlag("wbc-side-accordion-meta", props.metaTone, " is-" + props.metaTone),
    role: props.role || (props.menuItem ? "menuitem" : undefined),
  };
}

function wbcGripMenuSurfaceProps(menuOpen, menuDisabled, closing, menuContributions) {
  var hasContributions = Array.isArray(menuContributions) && menuContributions.length > 0;
  return {
    extraClass: (closing ? " is-closing" : "")
      + (hasContributions ? " has-contributions" : ""),
    role: menuOpen && !menuDisabled ? "menu" : undefined,
  };
}

function wbcOrderContextLayers(layers) {
  var order = ["system_prefix", "ephemeral", "messages"];
  var ordered = order.map(function (id) {
    return layers.find(function (layer) { return layer.id === id; });
  }).filter(Boolean);
  layers.forEach(function (layer) {
    if (order.indexOf(layer.id) === -1) ordered.push(layer);
  });
  return ordered;
}

function wbcContextSegHighlighted(seg, hoverTarget) {
  if (!hoverTarget || !seg) return false;
  if (hoverTarget.type === "layer") return seg.layerId === hoverTarget.id;
  return seg.id === hoverTarget.id;
}

function wbcContextRowHighlighted(kind, id, hoverTarget) {
  if (!hoverTarget) return false;
  if (kind === "row") return hoverTarget.layerId === id;
  if (kind === "layer") return hoverTarget.type === "layer" && hoverTarget.id === id;
  return hoverTarget.type === "seg" && hoverTarget.id === id;
}

function wbcContextHoverProps(kind, id, layerId, hoverTarget, onHover) {
  var props = wbcContextRowHighlighted(kind, id, hoverTarget) ? { "data-highlighted": "true" } : {};
  if (onHover) {
    var hoverType = kind === "row" ? "layer" : kind;
    props.onMouseEnter = function () { onHover({ type: hoverType, id: id, layerId: layerId }); };
    props.onMouseLeave = function () { onHover(null); };
  }
  return props;
}

function wbcContextSegProps(item, title, hoverTarget, onHover) {
  var highlighted = wbcContextSegHighlighted(item, hoverTarget);
  var props = {
    key: item.id,
    className: "wbc-ctx-seg " + (item.dotClass || "") + (highlighted ? " is-highlighted" : ""),
    style: { width: Math.max(1.5, item.pct) + "%" },
    title: title,
  };
  if (highlighted) props["data-highlighted"] = "true";
  if (onHover) {
    props.onMouseEnter = function () { onHover({ type: "seg", id: item.id, layerId: item.layerId }); };
    props.onMouseLeave = function () { onHover(null); };
  }
  return props;
}

function wbcSideFileVisual(file) {
  var kind = wbcAttachmentVisualKind(file);
  if (kind === "image") return { tone: "purple", icon: WBC_ICONS.image };
  if (kind === "pdf") return { tone: "red", icon: WBC_ICONS.pdf };
  if (kind === "code" || wbcFileViewKind(file) === "code") return { tone: "blue", icon: WBC_ICONS.code };
  if (kind === "document" || kind === "spreadsheet" || kind === "presentation" || kind === "text") {
    return { tone: "green", icon: WBC_ICONS.fileText };
  }
  if (kind === "archive" || kind === "audio" || kind === "video") return { tone: "amber", icon: WBC_ICONS.file };
  return { tone: "slate", icon: WBC_ICONS.file };
}

export {
  WBC_MAP_ITEM_ICONS,
  WBC_SIDE_TAB_TONES,
  WbcAnimatedPanelLayer,
  WbcCopyableId,
  WbcSideSplitDock,
  useWbcAnimatedPresence,
  wbcAccordionSectionClasses,
  wbcCacheBarColor,
  wbcContextHoverProps,
  wbcContextRowHighlighted,
  wbcContextSegHighlighted,
  wbcContextSegProps,
  wbcContextUsageState,
  wbcGripMenuSurfaceProps,
  wbcOrderContextLayers,
  wbcSideChangesMeta,
  wbcSideContextMeta,
  wbcSideFileVisual,
  wbcSideMetaSummary,
  wbcSideOverviewMeta,
  wbcWriteClipboardText,
}
