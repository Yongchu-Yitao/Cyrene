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
    dynamicContexts: data.dynamicContexts || null,
  };
}

function wbcContextUsageBase(state, compacted, count) {
  if (compacted) return wbcT("workbenchChat.ctx.compacted", "Compacted {n} times", { n: count });
  if (state && state.limit > 0) {
    return wbcT("workbenchChat.ctx.compactAt", "Compaction triggers at {pct}%", { pct: state.triggerPct });
  }
  return "";
}

function wbcContextUsageSuffix(dc) {
  var ctxCount = dc ? Number(dc.totalCount || 0) : 0;
  if (ctxCount === 1) return wbcT("workbenchChat.ctx.contextsUsedSuffixSingle", " · 1 context used");
  if (ctxCount > 1) return wbcT("workbenchChat.ctx.contextsUsedSuffix", " · {count} contexts used", { count: ctxCount });
  return "";
}

function wbcContextUsageNote(state) {
  var compaction = (state && state.compaction) || {};
  var count = Number(compaction.count || 0);
  var compacted = Boolean(compaction.active) && count > 0;
  var base = wbcContextUsageBase(state, compacted, count);
  var suffix = wbcContextUsageSuffix(state && state.dynamicContexts);
  var text = base ? (base + suffix) : suffix.replace(/^\s*·\s*/, "");
  return { text: text, hot: compacted };
}

function wbcFormatContextShare(tokens, ratio, formatTokens) {
  var num = Number(tokens || 0);
  var hasRatio = typeof ratio === "number" && Number.isFinite(ratio);
  if (num <= 0 && (!hasRatio || ratio <= 0)) return "—";
  var tokText = formatTokens(num);
  if (!hasRatio) return tokText;
  var pctVal = ratio * 100;
  var pctText = pctVal > 0 && pctVal < 1 ? "<1%" : (Math.round(pctVal) + "%");
  return tokText + " · " + pctText;
}

function wbcResolveDynamicContexts(data) {
  if (data && data.dynamicContexts && typeof data.dynamicContexts === "object") {
    return data.dynamicContexts;
  }
  var used = Number(data && data.contextUsed || 0);
  var limit = Number(data && data.contextLimit || 0);
  if (used <= 0) {
    return { totalCount: 0, current: null, switchedCount: 0, switchedTokens: 0, switchedRatio: null, archivedCount: 0, archivedTokens: 0, archivedRatio: null, switched: [], archived: [] };
  }
  return {
    totalCount: 1,
    current: { id: "shared", title: "", isDefault: true, status: "active", tokens: used, ratio: limit > 0 ? used / limit : null },
    switchedCount: 0,
    switchedTokens: 0,
    switchedRatio: limit > 0 ? 0 : null,
    archivedCount: 0,
    archivedTokens: 0,
    archivedRatio: limit > 0 ? 0 : null,
    switched: [],
    archived: [],
  };
}

function wbcDynamicContextLabel(item) {
  var defaultLabel = wbcT("workbenchChat.dynamicContext.defaultName", "Default context");
  if (!item) return defaultLabel;
  var title = String(item.title || "").trim();
  var id = String(item.id || "").trim();
  var isRawId = !!(title && id && title === id && /^ctx_[0-9a-f]+$/i.test(id));
  if (item.isDefault && (!title || isRawId)) return defaultLabel;
  if (title && !isRawId) return title;
  return wbcT("workbenchChat.dynamicContext.untitled", "Untitled");
}

function WbcDynamicContextGroupRow({ tone, label, count, tokens, ratio, items, formatTokens }) {
  var [open, setOpen] = useWbcState(false);
  var list = Array.isArray(items) ? items : [];
  var countTag = wbcT("workbenchChat.dynamicContext.countTag", "{count}", { count: count });
  var metric = count > 0 ? wbcFormatContextShare(tokens, ratio, formatTokens) : "—";

  if (!list.length) {
    return (
      <div className="wbc-dynctx-group">
        <div className="wbc-dynctx-row">
          <i className={"wbc-dynctx-dot is-" + tone} aria-hidden="true" />
          <span className="wbc-dynctx-label">
            <span>{label}</span>
            <small>{countTag}</small>
          </span>
          <em className="wbc-dynctx-metric">{metric}</em>
        </div>
      </div>
    );
  }

  return (
    <div className={"wbc-dynctx-group" + (open ? " is-open" : " is-collapsed")}>
      <button
        type="button"
        className="wbc-dynctx-row is-toggle"
        aria-expanded={open ? "true" : "false"}
        onClick={function () { setOpen(function (v) { return !v; }); }}
      >
        <i className={"wbc-dynctx-dot is-" + tone} aria-hidden="true" />
        <span className="wbc-dynctx-label">
          <span>{label}</span>
          <small>{countTag}</small>
        </span>
        <em className="wbc-dynctx-metric">{metric}</em>
        <span className="wbc-dynctx-chevron" aria-hidden="true">{WBC_ICONS.chevronDown}</span>
      </button>
      <div className="wbc-dynctx-collapse" aria-hidden={open ? "false" : "true"}>
        <div className="wbc-dynctx-collapse-inner">
          <div className="wbc-dynctx-sublist">
            {list.map(function (item) {
              var subMetric = wbcFormatContextShare(item.tokens, item.ratio, formatTokens);
              var itemName = wbcDynamicContextLabel(item);
              return (
                <div key={item.id} className="wbc-dynctx-subrow" title={item.summary || itemName}>
                  <span className="wbc-dynctx-subname">{itemName}</span>
                  <em className="wbc-dynctx-metric">{subMetric}</em>
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
}

function wbcDynamicContextCurrentView(current, fmt) {
  var name = wbcDynamicContextLabel(current);
  if (!current) return { name: name, title: name, metric: "—" };
  return {
    name: name,
    title: current.summary || name,
    metric: wbcFormatContextShare(current.tokens, current.ratio, fmt),
  };
}

function WbcDynamicContextSection({ data, formatTokens }) {
  var fmt = typeof formatTokens === "function" ? formatTokens : String;
  var dc = wbcResolveDynamicContexts(data);
  var totalCount = Number(dc.totalCount || 0);
  var currentView = wbcDynamicContextCurrentView(dc.current, fmt);
  var title = wbcT("workbenchChat.dynamicContext.title", "Dynamic context");
  var totalBadge = totalCount > 0
    ? wbcT("workbenchChat.dynamicContext.totalCount", "{count} total", { count: totalCount })
    : "—";

  return (
    <section className="workbench-side-section wbc-dynamic-context" aria-label={title}>
      <div className="wbc-context-empty-head wbc-dynctx-head">
        <span className="wbc-context-empty-label">{title}</span>
        <b>{totalBadge}</b>
      </div>
      {totalCount === 0 ? (
        <div className="wbc-context-empty-module">
          <div className="wbc-side-empty">
            <p>{wbcT("workbenchChat.dynamicContext.empty", "No dynamic context data yet.")}</p>
          </div>
        </div>
      ) : (
        <div className="wbc-dynctx-list">
          <div className="wbc-dynctx-group is-current">
            <div className="wbc-dynctx-row">
              <i className="wbc-dynctx-dot is-active" aria-hidden="true" />
              <span className="wbc-dynctx-label">
                <span>{wbcT("workbenchChat.dynamicContext.current", "Current context")}</span>
              </span>
              <em className="wbc-dynctx-metric">{currentView.metric}</em>
            </div>
            <div className="wbc-dynctx-current-title" title={currentView.title}>
              {currentView.name}
            </div>
          </div>
          <WbcDynamicContextGroupRow
            tone="switched"
            label={wbcT("workbenchChat.dynamicContext.switched", "Switched")}
            count={Number(dc.switchedCount || 0)}
            tokens={Number(dc.switchedTokens || 0)}
            ratio={dc.switchedRatio}
            items={dc.switched}
            formatTokens={fmt}
          />
          <WbcDynamicContextGroupRow
            tone="archived"
            label={wbcT("workbenchChat.dynamicContext.archived", "Archived")}
            count={Number(dc.archivedCount || 0)}
            tokens={Number(dc.archivedTokens || 0)}
            ratio={dc.archivedRatio}
            items={dc.archived}
            formatTokens={fmt}
          />
        </div>
      )}
    </section>
  );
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
  var order = ["system_prefix", "messages", "tools", "ephemeral", "turn_context"];
  var ordered = order.map(function (id) {
    return layers.find(function (layer) { return layer.id === id; });
  }).filter(Boolean);
  layers.forEach(function (layer) {
    if (order.indexOf(layer.id) === -1) ordered.push(layer);
  });
  return ordered;
}

function wbcContextToolBlockLabel(block) {
  if (block && (block.type === "tool_schema" || block.id === "tool.definitions")) {
    return wbcT("workbenchChat.ctxTools.definitions", "Tool definitions");
  }
  if (block && block.type === "tool_other") {
    var count = Number(block.otherToolCount || 0);
    return wbcT("workbenchChat.ctxTools.other", "Other tools ({count})", { count: count });
  }
  var raw = String((block && (block.toolName || block.reason)) || "").trim();
  if (!raw || raw === "tool") return wbcT("workbenchChat.ctx.seg.tool", "Tools");
  return wbcT("toolName." + raw, raw);
}

function wbcContextToolBlockTitle(block, label, formatTokens) {
  var calls = Number((block && block.callCount) || 0);
  var args = formatTokens(Number((block && block.argTokens) || 0));
  var results = formatTokens(Number((block && block.resultTokens) || 0));
  if (calls <= 0) return label + " · " + formatTokens(Number((block && block.tokens_est) || 0));
  if (calls === 1) {
    return wbcT(
      "workbenchChat.ctxTools.summarySingle",
      "{label} · 1 call · Args {args} / Results {results}",
      { label: label, args: args, results: results }
    );
  }
  return wbcT(
    "workbenchChat.ctxTools.summary",
    "{label} · {calls} calls · Args {args} / Results {results}",
    { label: label, calls: calls, args: args, results: results }
  );
}

function wbcContextToolDotClass(block, index) {
  if (block && block.type === "tool_other") return "sub tool-sub-other";
  var slot = Number(index) >= 0 ? (Number(index) % 6) : 0;
  return "sub tool-sub-" + slot;
}

function wbcContextLayerExplodeMin(itemCount) {
  var count = Math.max(1, Number(itemCount) || 1);
  return Math.min(96, Math.max(26, count * 10 + (count - 1) * 2));
}

function wbcContextLayerExploded(layerId, hoverTarget) {
  return Boolean(hoverTarget && hoverTarget.layerId === layerId);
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
  var hoverType = kind === "row" ? "layer" : kind;
  var props = {
    "data-ctx-hover-type": hoverType,
    "data-ctx-hover-id": id,
    "data-ctx-layer-id": layerId,
  };
  if (wbcContextRowHighlighted(kind, id, hoverTarget)) props["data-highlighted"] = "true";
  if (onHover) {
    props.onMouseEnter = function () { onHover({ type: hoverType, id: id, layerId: layerId }); };
  }
  return props;
}

function wbcContextLayerSectionHoverProps(layerId, onHover) {
  var props = {
    "data-ctx-hover-type": "layer",
    "data-ctx-hover-id": layerId,
    "data-ctx-layer-id": layerId,
  };
  if (!onHover) return props;
  props.onMouseEnter = function () {
    onHover(function (current) {
      return current && current.layerId === layerId
        ? current
        : { type: "layer", id: layerId, layerId: layerId };
    });
  };
  return props;
}

function wbcContextGroupProps(group, hoverTarget, onHover) {
  var exploded = wbcContextLayerExploded(group.layerId, hoverTarget);
  var layerLit = Boolean(hoverTarget && hoverTarget.type === "layer" && hoverTarget.id === group.layerId);
  var cls = "wbc-ctx-seg-group seg-" + group.layerId
    + (exploded ? " is-exploded" : "")
    + (layerLit ? " is-layer-lit" : "");
  var props = {
    key: group.id,
    className: cls,
    style: {
      flex: Math.max(1, Number(group.tokens) || 1) + " 1 0px",
      "--wbc-explode-min": wbcContextLayerExplodeMin(group.items.length) + "px",
    },
  };
  if (exploded) props["data-exploded"] = "true";
  return Object.assign(props, wbcContextLayerSectionHoverProps(group.layerId, onHover));
}

function wbcContextSegIsLit(item, hoverTarget) {
  if (item.single) return wbcContextSegHighlighted(item, hoverTarget);
  return Boolean(hoverTarget && hoverTarget.type === "seg" && hoverTarget.id === item.id);
}

function wbcContextSegHoverTarget(item) {
  if (item.single) return { type: "layer", id: item.layerId, layerId: item.layerId };
  return { type: "seg", id: item.id, layerId: item.layerId };
}

function wbcContextSegProps(item, title, hoverTarget, onHover) {
  var lit = wbcContextSegIsLit(item, hoverTarget);
  var kindCls = item.single ? "wbc-ctx-seg-single " : "wbc-ctx-seg-sub ";
  var dotCls = item.dotClass || "";
  var target = wbcContextSegHoverTarget(item);
  var props = {
    key: item.id,
    className: "wbc-ctx-seg " + kindCls + dotCls + (lit ? " is-highlighted" : ""),
    style: { flex: Math.max(1, Number(item.tokens) || 1) + " 1 0px" },
    title: title,
    "data-ctx-hover-type": target.type,
    "data-ctx-hover-id": target.id,
    "data-ctx-layer-id": target.layerId,
  };
  if (lit) props["data-highlighted"] = "true";
  if (onHover) {
    props.onMouseEnter = function () { onHover(target); };
  }
  return props;
}

function wbcSameContextHover(a, b) {
  if (a === b) return true;
  if (!a || !b) return false;
  return a.type === b.type && a.id === b.id && a.layerId === b.layerId;
}

function wbcResolveContextHoverFromElement(el, root) {
  if (!el || !root || typeof root.contains !== "function" || !root.contains(el)) return null;
  var node = typeof el.closest === "function" ? el.closest("[data-ctx-hover-type]") : null;
  if (!node || !root.contains(node)) return null;
  var type = node.getAttribute("data-ctx-hover-type");
  var id = node.getAttribute("data-ctx-hover-id");
  var layerId = node.getAttribute("data-ctx-layer-id");
  return type && id && layerId ? { type: type, id: id, layerId: layerId } : null;
}

function wbcScrollAncestorContains(event, root) {
  var src = event && event.target;
  return Boolean(root && src && typeof src.contains === "function" && src.contains(root));
}

function wbcResolveHoverScroller(root) {
  if (!root || typeof root.closest !== "function") return root;
  return root.closest(".wbc-side-body") || root;
}

function wbcSyncContextHoverAtPoint(pos, root, setHoverTarget) {
  if (!pos || !root || typeof document.elementFromPoint !== "function") return;
  var next = wbcResolveContextHoverFromElement(document.elementFromPoint(pos.x, pos.y), root);
  setHoverTarget(function (current) {
    return wbcSameContextHover(current, next) ? current : next;
  });
}

function useWbcContextHoverSync(rootRef, setHoverTarget, active) {
  var enabled = active !== false;
  var pointerRef = useWbcRef(null);
  var rafRef = useWbcRef(0);

  useWbcEffect(function () {
    var root = enabled && rootRef ? rootRef.current : null;
    if (!root || typeof window === "undefined" || typeof document === "undefined") return undefined;
    var scroller = wbcResolveHoverScroller(root);

    function flush() {
      rafRef.current = 0;
      wbcSyncContextHoverAtPoint(pointerRef.current, rootRef.current, setHoverTarget);
    }

    function schedule() {
      if (!pointerRef.current || rafRef.current) return;
      if (typeof window.requestAnimationFrame === "function") {
        rafRef.current = -1;
        var id = window.requestAnimationFrame(flush);
        if (rafRef.current === -1) rafRef.current = id;
      } else {
        flush();
      }
    }

    function recordPointer(event) {
      if (event && typeof event.clientX === "number") {
        pointerRef.current = { x: event.clientX, y: event.clientY };
      }
    }

    function clearPointer() {
      pointerRef.current = null;
      setHoverTarget(null);
    }

    function onAnyScroll(event) {
      if (wbcScrollAncestorContains(event, rootRef.current)) schedule();
    }

    scroller.addEventListener("pointermove", recordPointer, { passive: true });
    scroller.addEventListener("wheel", recordPointer, { passive: true });
    scroller.addEventListener("pointerleave", clearPointer, { passive: true });
    window.addEventListener("scroll", onAnyScroll, { capture: true, passive: true });
    return function () {
      if (rafRef.current && typeof window.cancelAnimationFrame === "function") {
        window.cancelAnimationFrame(rafRef.current);
      }
      rafRef.current = 0;
      scroller.removeEventListener("pointermove", recordPointer);
      scroller.removeEventListener("wheel", recordPointer);
      scroller.removeEventListener("pointerleave", clearPointer);
      window.removeEventListener("scroll", onAnyScroll, true);
    };
  }, [rootRef, setHoverTarget, enabled]);
}

function wbcContextBlockEntry(layerId, block, index, helpers) {
  var tokens = Number((block && block.tokens_est) || 0);
  if (tokens <= 0) return null;
  var fmt = helpers.formatTokens;
  if (layerId === "tools") {
    var toolKey = String(block.id || block.toolName || index);
    var toolLabel = wbcContextToolBlockLabel(block);
    return {
      key: toolKey,
      id: layerId + "-" + toolKey,
      layerId: layerId,
      tokens: tokens,
      label: toolLabel,
      dotClass: wbcContextToolDotClass(block, index),
      title: wbcContextToolBlockTitle(block, toolLabel, fmt),
      count: Number(block.callCount || 0),
      isOther: block.type === "tool_other",
    };
  }
  if (layerId === "messages") {
    var msgKey = String(block.type || "");
    var msgLabel = helpers.messageLabel(msgKey);
    return {
      key: msgKey,
      id: layerId + "-" + msgKey,
      layerId: layerId,
      tokens: tokens,
      label: msgLabel,
      dotClass: "sub msg-sub seg-" + msgKey,
      title: msgLabel + " · " + fmt(tokens),
      count: 0,
      isOther: false,
    };
  }
  var sysKey = String(block.id || index);
  var sysLabel = helpers.systemLabel(block);
  return {
    key: sysKey,
    id: layerId + "-" + sysKey,
    layerId: layerId,
    tokens: tokens,
    label: sysLabel,
    dotClass: "sub sys-sub sys-sub-" + helpers.systemColorIndex(block),
    title: sysLabel + " · " + fmt(tokens),
    count: 0,
    isOther: false,
  };
}

function wbcBuildContextLayerEntries(layers, helpers) {
  var expandable = { system_prefix: true, messages: true, tools: true };
  return wbcOrderContextLayers(layers).map(function (layer) {
    var tokens = Number((layer && layer.totalTokens) || 0);
    if (tokens <= 0) return null;
    var label = wbcT("workbenchChat.ctxBlocks.layer." + layer.id, layer.label);
    var blocks = Array.isArray(layer.blocks) ? layer.blocks : [];
    var items = expandable[layer.id]
      ? blocks.map(function (block, idx) {
          return wbcContextBlockEntry(layer.id, block, idx, helpers);
        }).filter(Boolean)
      : [];
    return {
      id: layer.id,
      layerId: layer.id,
      label: label,
      tokens: tokens,
      multi: items.length > 0,
      items: items,
      dotClass: "seg-" + layer.id,
      title: label + " · " + helpers.formatTokens(tokens),
    };
  }).filter(Boolean);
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
  WbcDynamicContextSection,
  WbcSideSplitDock,
  useWbcAnimatedPresence,
  useWbcContextHoverSync,
  wbcAccordionSectionClasses,
  wbcBuildContextLayerEntries,
  wbcCacheBarColor,
  wbcContextGroupProps,
  wbcContextHoverProps,
  wbcContextLayerExplodeMin,
  wbcContextLayerExploded,
  wbcContextLayerSectionHoverProps,
  wbcContextRowHighlighted,
  wbcContextSegHighlighted,
  wbcContextSegProps,
  wbcContextToolBlockLabel,
  wbcContextToolBlockTitle,
  wbcContextToolDotClass,
  wbcContextUsageNote,
  wbcContextUsageState,
  wbcFormatContextShare,
  wbcGripMenuSurfaceProps,
  wbcOrderContextLayers,
  wbcResolveContextHoverFromElement,
  wbcResolveDynamicContexts,
  wbcSameContextHover,
  wbcSideChangesMeta,
  wbcSideContextMeta,
  wbcSideFileVisual,
  wbcSideMetaSummary,
  wbcSideOverviewMeta,
  wbcWriteClipboardText,
}
