import { workbenchServices } from "../../shared/runtime/services.jsx"
import { useWbcEffect, useWbcLayoutEffect, useWbcMemo, useWbcRef, useWbcState, wbcAttachmentTypeLabel, wbcT } from "../../workbench-chat.jsx"
import { presentCardSubmission } from "./message-presentation.mjs"

function wbcConversationResizeActive(thread) {
  var classes = document.body.classList;
  return !!(thread && (thread.wbcResizeActive || thread.wbcDisclosureActive))
    || classes.contains("wbc-resizing-side-agent")
    || classes.contains("wbc-resizing-pane-column")
    || classes.contains("wbc-resizing-pane-row");
}

function wbcConversationMarkersEqual(left, right) {
  if (left === right) return true;
  if (!Array.isArray(left) || left.length !== right.length) return false;
  for (var index = 0; index < right.length; index += 1) {
    if (
      left[index].index !== right[index].index
      || left[index].id !== right[index].id
      || left[index].ordinal !== right[index].ordinal
      || left[index].role !== right[index].role
      || left[index].label !== right[index].label
      || left[index].text !== right[index].text
    ) return false;
  }
  return true;
}

class WbcConversationNavigatorObserver {
  constructor(thread, setSnapshot) {
    this.thread = thread;
    this.setSnapshot = setSnapshot;
    this.raf = 0;
    this.items = [];
    this.centers = [];
    this.markers = [];
    this.itemsDirty = true;
    this.dirtyFrom = 0;
    this.clientHeight = Math.max(1, thread.clientHeight);
    this.observedItems = new Set();
    this.measure = this.measure.bind(this);
    this.scheduleMeasure = this.scheduleMeasure.bind(this);
    this.invalidateAll = this.invalidateAll.bind(this);
    this.invalidateItems = this.invalidateItems.bind(this);
    this.itemObserver = typeof ResizeObserver === "function"
      ? new ResizeObserver(this.onItemResize.bind(this))
      : null;
    this.threadObserver = typeof ResizeObserver === "function"
      ? new ResizeObserver(this.invalidateAll)
      : null;
    this.mutationObserver = typeof MutationObserver === "function"
      ? new MutationObserver(this.invalidateItems)
      : null;
  }

  onItemResize(entries) {
    if (wbcConversationResizeActive(this.thread)) { this.dirtyFrom = 0; return; }
    entries.forEach(function (entry) {
      var index = this.items.indexOf(entry.target);
      if (index >= 0) this.dirtyFrom = Math.min(this.dirtyFrom, index);
    }, this);
    this.scheduleMeasure();
  }

  refreshItems() {
    var nextItems = Array.prototype.slice.call(this.thread.querySelectorAll(":scope > [data-wbc-nav-item='true']"));
    if (this.itemObserver) {
      this.observedItems.forEach(function (item) {
        if (nextItems.indexOf(item) >= 0) return;
        this.itemObserver.unobserve(item);
        this.observedItems.delete(item);
      }, this);
      nextItems.forEach(function (item) {
        if (this.observedItems.has(item)) return;
        this.observedItems.add(item);
        this.itemObserver.observe(item);
      }, this);
    }
    this.items = nextItems;
    this.centers.length = nextItems.length;
    this.markers = nextItems.map(function (item, index) {
      var role = String(item.dataset.wbcNavRole || "assistant");
      var rawOrdinal = item.dataset.wbcNavOrdinal;
      var ordinal = rawOrdinal !== undefined && rawOrdinal !== "" ? Number(rawOrdinal) : null;
      return {
        index: index,
        id: String(item.dataset.wbcNavId || ""),
        ordinal: Number.isFinite(ordinal) ? ordinal : null,
        clientRequestId: String(item.dataset.wbcNavReqId || ""),
        role: role,
        label: String(item.dataset.wbcNavLabel || ""),
        text: String(item.dataset.wbcNavText || item.dataset.wbcNavLabel || ""),
      };
    });
    this.itemsDirty = false;
    this.dirtyFrom = 0;
  }

  activeMarker() {
    var viewportCenter = this.thread.scrollTop + this.clientHeight * 0.42;
    var low = 0;
    var high = this.centers.length;
    while (low < high) {
      var middle = (low + high) >> 1;
      if (this.centers[middle] < viewportCenter) low = middle + 1;
      else high = middle;
    }
    var after = Math.min(low, this.centers.length - 1);
    var before = Math.max(0, after - 1);
    return this.centers.length === 0
      ? -1
      : (Math.abs(this.centers[before] - viewportCenter) <= Math.abs(this.centers[after] - viewportCenter) ? before : after);
  }

  measure() {
    this.raf = 0;
    if (wbcConversationResizeActive(this.thread)) return;
    if (this.itemsDirty) this.refreshItems();
    if (this.dirtyFrom < this.items.length) {
      for (var index = this.dirtyFrom; index < this.items.length; index += 1) {
        this.centers[index] = this.items[index].offsetTop + this.items[index].offsetHeight / 2;
      }
    }
    this.dirtyFrom = Infinity;
    var active = this.activeMarker();
    var markers = this.markers;
    this.setSnapshot(function (current) {
      var visible = markers.length > 5;
      if (current.visible === visible && current.active === active && wbcConversationMarkersEqual(current.markers, markers)) return current;
      return { visible: visible, active: active, markers: markers };
    });
  }

  scheduleMeasure() {
    if (wbcConversationResizeActive(this.thread) || this.raf) return;
    this.raf = requestAnimationFrame(this.measure);
  }

  invalidateAll() {
    this.clientHeight = Math.max(1, this.thread.clientHeight);
    this.dirtyFrom = 0;
    this.scheduleMeasure();
  }

  invalidateItems() {
    this.itemsDirty = true;
    this.dirtyFrom = 0;
    this.scheduleMeasure();
  }

  start() {
    if (this.threadObserver) this.threadObserver.observe(this.thread);
    if (this.mutationObserver) this.mutationObserver.observe(this.thread, { childList: true });
    this.thread.addEventListener("workbench:transcript-resize-end", this.invalidateAll);
    this.thread.addEventListener("scroll", this.scheduleMeasure, { passive: true });
    window.addEventListener("resize", this.invalidateAll);
    window.addEventListener("workbench:split-resize-end", this.invalidateAll);
    this.scheduleMeasure();
  }

  stop() {
    if (this.raf) cancelAnimationFrame(this.raf);
    if (this.threadObserver) this.threadObserver.disconnect();
    if (this.itemObserver) this.itemObserver.disconnect();
    if (this.mutationObserver) this.mutationObserver.disconnect();
    this.thread.removeEventListener("workbench:transcript-resize-end", this.invalidateAll);
    this.thread.removeEventListener("scroll", this.scheduleMeasure);
    window.removeEventListener("resize", this.invalidateAll);
    window.removeEventListener("workbench:split-resize-end", this.invalidateAll);
  }
}

function wbcFormatNavIndex(value) {
  return String(value).padStart(2, "0");
}

function WbcConversationNavigator({
  threadRef,
  chatId,
  messageGeneration,
  chatHistoryBefore,
  chatMessageCount,
  oldestLoadedOrdinal,
  hasEarlierHistory,
  onLoadUntil,
  onJumpStart,
  messagesRevision,
}) {
  var [snapshot, setSnapshot] = useWbcState({ visible: false, active: -1, markers: [] });
  var remoteItems = useConversationNavigationIndex(
    chatId,
    messageGeneration,
    chatHistoryBefore,
    chatMessageCount,
    hasEarlierHistory
  );

  useWbcEffect(function () {
    var thread = threadRef.current;
    if (!thread) return undefined;
    var observer = new WbcConversationNavigatorObserver(thread, setSnapshot);
    observer.start();
    return function () { observer.stop(); };
  }, [threadRef, chatId, messagesRevision]);

  var jump = useConversationNavigatorJump(
    threadRef,
    chatId,
    messageGeneration,
    messagesRevision,
    onLoadUntil,
    onJumpStart
  );

  var merged = useWbcMemo(function () {
    return wbcMergeNavigationMarkers(remoteItems, snapshot.markers, {
      hasEarlierHistory: Boolean(hasEarlierHistory),
      oldestLoadedOrdinal: oldestLoadedOrdinal,
      domActive: snapshot.active,
    });
  }, [remoteItems, snapshot.markers, snapshot.active, hasEarlierHistory, oldestLoadedOrdinal]);

  if (merged.markers.length <= 5) return null;
  return (
    <WbcConversationNavigatorPanel
      markers={merged.markers}
      active={merged.active}
      loadingKey={jump.loadingKey}
      onJump={jump.jumpToMarker}
    />
  );
}

function useConversationNavigatorJump(threadRef, chatId, messageGeneration, messagesRevision, onLoadUntil, onJumpStart) {
  var [pendingJump, setPendingJump] = useWbcState(null);
  var jumpSeqRef = useWbcRef(0);

  useWbcEffect(function () {
    jumpSeqRef.current += 1;
    setPendingJump(null);
  }, [chatId, messageGeneration]);

  useWbcLayoutEffect(function () {
    if (!pendingJump) return;
    var thread = threadRef.current;
    if (!thread) return;
    var target = wbcFindNavDomNode(thread, pendingJump);
    if (!target && pendingJump.ready) target = wbcFindNearestNavDomNode(thread, pendingJump.ordinal);
    if (target) {
      wbcScrollThreadToNavNode(thread, target, true);
      setPendingJump(null);
    } else if (pendingJump.ready) {
      setPendingJump(null);
    }
  }, [pendingJump, messagesRevision, threadRef]);

  function jumpToMarker(marker) {
    var thread = threadRef.current;
    if (!thread || !marker) return;
    var existing = wbcFindNavDomNode(thread, marker);
    if (existing) {
      jumpSeqRef.current += 1;
      setPendingJump(null);
      wbcScrollThreadToNavNode(thread, existing, false);
      return;
    }
    if (marker.ordinal == null || typeof onLoadUntil !== "function") return;
    var seq = jumpSeqRef.current + 1;
    jumpSeqRef.current = seq;
    if (typeof onJumpStart === "function") onJumpStart();
    setPendingJump({ seq: seq, key: marker.key, id: marker.id, ordinal: marker.ordinal, ready: false });
    Promise.resolve(onLoadUntil(marker.ordinal)).then(function (loaded) {
      if (jumpSeqRef.current !== seq) return;
      if (!loaded) { setPendingJump(null); return; }
      setPendingJump(function (current) {
        return current && current.seq === seq ? { ...current, ready: true } : current;
      });
    }).catch(function () {
      if (jumpSeqRef.current === seq) setPendingJump(null);
    });
  }

  return { loadingKey: pendingJump ? pendingJump.key : "", jumpToMarker: jumpToMarker };
}

function WbcConversationNavigatorPanel({ markers, active, loadingKey, onJump }) {
  var totalCount = markers.length;
  var activeNumber = active >= 0 ? Math.min(totalCount, active + 1) : 1;
  var firstLabel = wbcT("workbenchChat.navigation.first", "Jump to first message");
  var lastLabel = wbcT("workbenchChat.navigation.last", "Jump to latest message");
  return (
    <nav className="wbc-conversation-nav" data-cyrene-revision-volatile="true" aria-label={wbcT("workbenchChat.navigation.label", "Conversation navigation")}>
      <button type="button" className="wbc-conversation-nav-trigger" aria-label={wbcT("workbenchChat.navigation.label", "Conversation navigation")}>
        <span /><span /><span /><span /><span />
      </button>
      <div className="wbc-conversation-nav-panel">
        <div className="wbc-conversation-nav-heading">
          <span className="wbc-conversation-nav-title">
            <WbcNavHeadingIcon />
            <span>{wbcT("workbenchChat.navigation.messages", "Your messages")}</span>
          </span>
          <span className="wbc-conversation-nav-actions">
            <span className="wbc-conversation-nav-pos">
              <b>{wbcFormatNavIndex(activeNumber)}</b>
              <span className="wbc-conversation-nav-pos-sep">/</span>
              <span>{wbcFormatNavIndex(totalCount)}</span>
            </span>
            <span className="wbc-conversation-nav-jumps">
              <button
                type="button"
                className="wbc-conversation-nav-jump"
                title={firstLabel}
                aria-label={firstLabel}
                onClick={function () { onJump(markers[0]); }}
              >
                <WbcNavChevronIcon direction="up" />
              </button>
              <button
                type="button"
                className="wbc-conversation-nav-jump"
                title={lastLabel}
                aria-label={lastLabel}
                onClick={function () { onJump(markers[totalCount - 1]); }}
              >
                <WbcNavChevronIcon direction="down" />
              </button>
            </span>
          </span>
        </div>
        <div className="wbc-conversation-nav-list">
          {markers.map(function (marker) {
            var isActive = marker.index === active;
            var isLoading = Boolean(loadingKey && loadingKey === marker.key);
            return (
              <button
                type="button"
                key={marker.key}
                className={"wbc-conversation-marker " + marker.role + (isActive ? " active" : "") + (isLoading ? " loading" : "")}
                aria-label={wbcT("workbenchChat.navigation.jump", "Jump to: {label}", { label: marker.label })}
                aria-current={isActive ? "location" : undefined}
                aria-busy={isLoading ? "true" : undefined}
                onClick={function () { onJump(marker); }}
              >
                <span className="wbc-conversation-marker-index">{wbcFormatNavIndex(marker.index + 1)}</span>
                <span className="wbc-conversation-marker-text">{marker.text}</span>
                <span className="wbc-conversation-marker-end" aria-hidden="true">
                  <span className="wbc-conversation-marker-dot" />
                  <WbcNavArrowIcon />
                </span>
              </button>
            );
          })}
        </div>
      </div>
    </nav>
  );
}

function useConversationNavigationIndex(chatId, messageGeneration, chatHistoryBefore, chatMessageCount, hasEarlierHistory) {
  var [remote, setRemote] = useWbcState({ key: "", items: null });
  var generation = messageGeneration ?? 0;
  var navKey = chatId ? JSON.stringify([chatId, generation]) : "";

  useWbcEffect(function () {
    if (!chatId || !hasEarlierHistory) return undefined;
    var chatService = workbenchServices.chat && workbenchServices.chat();
    var model = chatService && chatService.Model;
    if (!model || typeof model.getChatNavigation !== "function") return undefined;
    var controller = new AbortController();
    model.getChatNavigation(chatId, { signal: controller.signal, toast: false }).then(function (payload) {
      if (controller.signal.aborted || !payload || !Array.isArray(payload.items)) return;
      if ((payload.messageGeneration ?? 0) !== generation) return;
      setRemote({ key: navKey, items: payload.items });
    }).catch(function () {});
    return function () { controller.abort(); };
  }, [chatId, generation, chatHistoryBefore, chatMessageCount, hasEarlierHistory, navKey]);

  return remote.key === navKey ? remote.items : null;
}

function wbcFormatNavigationMarker(item) {
  var presented = presentCardSubmission(item || {});
  var prefix = wbcT("workbenchChat.navigation.you", "You");
  var contentPreview = String(presented.content ?? "").trim();
  var attachments = Array.isArray(presented.attachments) ? presented.attachments : [];
  var attachmentTypes = [];
  attachments.forEach(function (file) {
    var type = wbcAttachmentTypeLabel(file);
    if (type && attachmentTypes.indexOf(type) === -1) attachmentTypes.push(type);
  });
  var attachmentPreview = attachmentTypes.slice(0, 2).join(" · ");
  if (attachmentTypes.length === 1 && attachments.length > 1) attachmentPreview += " × " + attachments.length;
  if (attachmentTypes.length > 2) attachmentPreview += " · +" + (attachmentTypes.length - 2);
  var preview = contentPreview || attachmentPreview || prefix;
  return {
    role: "user",
    label: contentPreview ? prefix + ": " + preview : preview,
    text: preview,
  };
}

function wbcNavigationMarkerKey(marker, fallbackIndex) {
  if (marker && marker.id) return "id:" + marker.id;
  if (marker && marker.ordinal != null) return "ord:" + marker.ordinal;
  return "idx:" + fallbackIndex;
}

function wbcIndexLoadedMarkers(loaded) {
  var byId = new Map();
  var byOrdinal = new Map();
  var byReq = new Map();
  loaded.forEach(function (marker, index) {
    if (marker.id && !byId.has(marker.id)) byId.set(marker.id, index);
    if (marker.ordinal != null && !byOrdinal.has(marker.ordinal)) byOrdinal.set(marker.ordinal, index);
    if (marker.clientRequestId && !byReq.has(marker.clientRequestId)) byReq.set(marker.clientRequestId, index);
  });
  return { byId: byId, byOrdinal: byOrdinal, byReq: byReq };
}

function wbcMatchLoadedMarkerIndex(item, ordinal, lookup) {
  if (item.id && lookup.byId.has(item.id)) return lookup.byId.get(item.id);
  if (ordinal != null && lookup.byOrdinal.has(ordinal)) return lookup.byOrdinal.get(ordinal);
  if (item.clientRequestId && lookup.byReq.has(item.clientRequestId)) return lookup.byReq.get(item.clientRequestId);
  return -1;
}

function wbcMergeNavigationMarkers(remoteItems, domMarkers, options, formatMarker) {
  var loaded = Array.isArray(domMarkers) ? domMarkers : [];
  var opts = options || {};
  var formatter = formatMarker || wbcFormatNavigationMarker;
  if (!opts.hasEarlierHistory || !Array.isArray(remoteItems) || !remoteItems.length) {
    return {
      markers: loaded.map(function (marker, index) {
        return { ...marker, index: index, domIndex: index, key: wbcNavigationMarkerKey(marker, index), loaded: true };
      }),
      active: opts.domActive >= 0 && opts.domActive < loaded.length ? opts.domActive : -1,
    };
  }
  var cutoff = opts.oldestLoadedOrdinal;
  var lookup = wbcIndexLoadedMarkers(loaded);
  var matchedDom = new Set();
  var merged = [];
  remoteItems.forEach(function (item) {
    if (!item) return;
    var ordinal = item.ordinal != null ? Number(item.ordinal) : null;
    if (cutoff != null && ordinal != null && ordinal >= cutoff) return;
    var domIdx = wbcMatchLoadedMarkerIndex(item, ordinal, lookup);
    if (domIdx >= 0 && !matchedDom.has(domIdx)) {
      matchedDom.add(domIdx);
      var domMarker = loaded[domIdx];
      merged.push({ ...domMarker, index: merged.length, domIndex: domIdx, key: wbcNavigationMarkerKey(domMarker, merged.length), loaded: true });
      return;
    }
    var meta = formatter(item);
    var entry = {
      index: merged.length,
      domIndex: -1,
      id: String(item.id || ""),
      ordinal: ordinal,
      clientRequestId: String(item.clientRequestId || ""),
      role: meta.role,
      label: meta.label,
      text: meta.text,
      loaded: false,
    };
    entry.key = wbcNavigationMarkerKey(entry, merged.length);
    merged.push(entry);
  });
  loaded.forEach(function (marker, domIdx) {
    if (matchedDom.has(domIdx)) return;
    merged.push({ ...marker, index: merged.length, domIndex: domIdx, key: wbcNavigationMarkerKey(marker, merged.length), loaded: true });
  });
  var active = opts.domActive >= 0
    ? merged.findIndex(function (marker) { return marker.domIndex === opts.domActive; })
    : -1;
  if (active < 0 && merged.length > 0) active = merged.length - 1;
  return { markers: merged, active: active };
}

function wbcFindNavDomNode(thread, target) {
  if (!thread || !target) return null;
  var nodes = Array.prototype.slice.call(thread.querySelectorAll(":scope > [data-wbc-nav-item='true']"));
  if (target.domIndex != null && target.domIndex >= 0 && nodes[target.domIndex]) {
    var direct = nodes[target.domIndex];
    if (!target.id || String(direct.dataset.wbcNavId || "") === target.id) return direct;
  }
  if (target.id) {
    var byId = nodes.find(function (node) { return String(node.dataset.wbcNavId || "") === target.id; });
    if (byId) return byId;
  }
  if (target.ordinal != null) {
    var wanted = String(target.ordinal);
    var byOrdinal = nodes.find(function (node) { return String(node.dataset.wbcNavOrdinal || "") === wanted; });
    if (byOrdinal) return byOrdinal;
  }
  return null;
}

function wbcFindNearestNavDomNode(thread, targetOrdinal) {
  if (!thread || targetOrdinal == null) return null;
  var nodes = Array.prototype.slice.call(thread.querySelectorAll(":scope > [data-wbc-nav-item='true']"));
  var best = null;
  var bestDistance = Infinity;
  nodes.forEach(function (node) {
    var raw = node.dataset.wbcNavOrdinal;
    if (raw === undefined || raw === "") return;
    var distance = Math.abs(Number(raw) - targetOrdinal);
    if (distance < bestDistance) {
      bestDistance = distance;
      best = node;
    }
  });
  return best;
}

function wbcScrollThreadToNavNode(thread, target, instant) {
  var reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  thread.scrollTo({
    top: Math.max(0, target.offsetTop - 18),
    behavior: instant || reducedMotion ? "auto" : "smooth",
  });
}

function WbcNavHeadingIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <line x1="8" y1="6" x2="21" y2="6" />
      <line x1="8" y1="12" x2="21" y2="12" />
      <line x1="8" y1="18" x2="21" y2="18" />
      <circle cx="4" cy="6" r="1" />
      <circle cx="4" cy="12" r="1" />
      <circle cx="4" cy="18" r="1" />
    </svg>
  );
}

function WbcNavChevronIcon({ direction }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {direction === "up"
        ? <polyline points="18 15 12 9 6 15" />
        : <polyline points="6 9 12 15 18 9" />}
    </svg>
  );
}

function WbcNavArrowIcon() {
  return (
    <svg className="wbc-conversation-marker-arrow" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <line x1="5" y1="12" x2="19" y2="12" />
      <polyline points="13 6 19 12 13 18" />
    </svg>
  );
}

export { WbcConversationNavigator }
export { wbcFindNavDomNode, wbcMergeNavigationMarkers }
