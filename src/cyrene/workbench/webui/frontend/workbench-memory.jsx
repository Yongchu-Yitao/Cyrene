import { workbenchServices } from "./shared/runtime/services.jsx"
import { openDoctor } from "./features/doctor/doctor.jsx"
import { createPendingMemorySelection } from "./shared/runtime/pending-module-selection.jsx"
import { MemoryMetaSelects, MemoryModalHeader } from "./features/memory/memory-modal.jsx"
import { SkillLearningWorkspace } from "./features/memory/skill-learning/skill-learning-view.jsx"
import { MemoryCommandIsland } from "./features/memory/memory-toolbar.jsx"
// Workbench Memory page.
//
// This page owns its model, components and styles, and talks to the
// workspace-scoped `/api/workbench/memory/*` backend, passing the
// active project id as the `workspace` so every project/workspace owns a
// separate memory store. Cross-workspace memory is intentionally not surfaced.
// The embedded skill-learning panel is also implemented here instead of reusing
// another page; it calls the learning APIs directly.
(function () {
  var useState = React.useState;
  var useEffect = React.useEffect;
  var useMemo = React.useMemo;
  var useRef = React.useRef;
  var h = React.createElement;

  // Keep one snapshot per project instead of making project switches share a
  // single piece of component state. The page remains mounted by the Workbench
  // shell, so this cache makes a recently visited project paint synchronously
  // while always revalidating it in the background. The cache is a paint
  // optimization only; it must never suppress a freshness check.
  var memoryPageCache = {
    payloads: {},
    pending: {},
  };
  function fetchMemoryPayload(workspace, client) {
    if (memoryPageCache.pending[workspace]) return memoryPageCache.pending[workspace];
    var request = client.list().then(function (payload) {
      memoryPageCache.payloads[workspace] = { value: payload, updatedAt: Date.now() };
      return payload;
    });
    memoryPageCache.pending[workspace] = request;
    request.then(function () {
      if (memoryPageCache.pending[workspace] === request) delete memoryPageCache.pending[workspace];
    }, function () {
      if (memoryPageCache.pending[workspace] === request) delete memoryPageCache.pending[workspace];
    });
    return request;
  }

  function useMemoryT() {
    var i18n = workbenchServices.i18n().use();
    return function (key, fallback, params) {
      return i18n.t(key, params || null, fallback);
    };
  }

  // ── date helpers ─────────────────────────────────────────────────────
  function parseDate(s) {
    if (!s) return null;
    var d = new Date(String(s).length <= 10 ? String(s) + "T00:00:00" : s);
    return isNaN(d.getTime()) ? null : d;
  }
  function pad2(n) { return (n < 10 ? "0" : "") + n; }
  // Relative label for list cards: today / yesterday / MM-DD / YYYY-MM-DD.
  function formatRel(s, t) {
    var d = parseDate(s);
    if (!d) return "—";
    var now = new Date();
    var startToday = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    var startThat = new Date(d.getFullYear(), d.getMonth(), d.getDate());
    var days = Math.round((startToday - startThat) / 86400000);
    if (days === 0) return t ? t("memory.today", "Today") : "Today";
    if (days === 1) return t ? t("memory.yesterday", "Yesterday") : "Yesterday";
    if (d.getFullYear() === now.getFullYear()) return pad2(d.getMonth() + 1) + "-" + pad2(d.getDate());
    return d.getFullYear() + "-" + pad2(d.getMonth() + 1) + "-" + pad2(d.getDate());
  }
  function formatFull(s) {
    var d = parseDate(s);
    if (!d) return "—";
    return d.getFullYear() + "-" + pad2(d.getMonth() + 1) + "-" + pad2(d.getDate());
  }

  // ── classification metadata (icon + tone per category) ───────────────
  function svg(props) {
    var children = Array.prototype.slice.call(arguments, 1);
    var svgProps = Object.assign({ viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 1.7, strokeLinecap: "round", strokeLinejoin: "round" }, props);
    return h.apply(null, ["svg", svgProps].concat(children));
  }
  var ICON = {
    all: function (s) { return svg({ width: s, height: s, fill: "currentColor", stroke: "none" }, h("path", { d: "M12 3.6 14 9.4 20 11l-6 1.6L12 18l-2-5.4L4 11l6-1.6Z" })); },
    learning: function (s) { return svg({ width: s, height: s, fill: "currentColor", stroke: "none" }, h("path", { d: "M13.6 2.5 4.7 13.1h6.1l-1.4 8.4 9.9-12.1h-6.2Z" })); },
    preference: function (s) { return svg({ width: s, height: s, fill: "currentColor", stroke: "none" }, h("path", { d: "M12 20s-7-4.3-7-9.3A3.7 3.7 0 0 1 12 7a3.7 3.7 0 0 1 7 3.7C19 15.7 12 20 12 20Z" })); },
    project: function (s) { return svg({ width: s, height: s }, h("path", { d: "M4 7.5A1.5 1.5 0 0 1 5.5 6h4l2 2.2H19a1.5 1.5 0 0 1 1.5 1.5V17a1.5 1.5 0 0 1-1.5 1.5H5.5A1.5 1.5 0 0 1 4 17Z" })); },
    habit: function (s) { return svg({ width: s, height: s }, h("circle", { cx: 12, cy: 12, r: 8 }), h("path", { d: "M12 7.5V12l3 2" })); },
    fact: function (s) { return svg({ width: s, height: s }, h("circle", { cx: 12, cy: 8.2, r: 3.4 }), h("path", { d: "M5.5 19a6.5 6.5 0 0 1 13 0" })); },
    conversation: function (s) { return svg({ width: s, height: s }, h("path", { d: "M20 11.4a6.9 6.9 0 0 1-9.6 6.4L5 19l1.1-4.1A6.9 6.9 0 1 1 20 11.4Z" })); },
    detail: function (s) { return svg({ width: s, height: s }, h("path", { d: "M6.5 3.5h7.8l3.7 3.7v13.3H6.5Z" }), h("path", { d: "M14 3.5v4h4M9.5 11.5h5M9.5 15.5h5" })); },
    history: function (s) { return svg({ width: s, height: s }, h("path", { d: "M4.5 9.5V4.8m0 4.7h4.7M5 9a8 8 0 1 1-.6 5.7" }), h("path", { d: "M12 7.5V12l3.1 1.8" })); },
  };
  var CATS = {
    preference: { label: "Personal preferences", tone: "rose" },
    project: { label: "Project context", tone: "green" },
    habit: { label: "Work habits", tone: "blue" },
    fact: { label: "Facts", tone: "amber" },
    conversation: { label: "Conversation habits", tone: "violet" },
  };
  var CAT_ORDER = ["preference", "project", "habit", "fact", "conversation"];
  var SOURCE_TONE = { conversation: "violet", knowledge: "amber", manual: "green", agent: "blue", other: "slate" };
  var CONF_TONE = { high: "green", medium: "amber", low: "slate" };

  function catLabel(id, t) {
    var fallback = (CATS[id] && CATS[id].label) || id || "—";
    return t ? t("memory.category." + id, fallback) : fallback;
  }
  function catMeta(id, t) {
    var meta = CATS[id] || { tone: "slate" };
    return { label: catLabel(id, t), tone: meta.tone };
  }
  function sourceLabel(id, t) {
    var raw = String(id || "other");
    return t ? t("memory.source." + raw, raw) : raw;
  }
  function confidenceLabel(id, t) {
    var raw = String(id || "auto");
    return raw === "auto" ? (t ? t("memory.auto", "Automatic") : "Automatic") : (t ? t("memory.confidence." + raw, raw) : raw);
  }
  function citationSourceLabel(id, t) {
    var raw = String(id || "other");
    return t ? t("memory.citationSource." + raw, sourceLabel(raw, t)) : raw;
  }
  function historyActionLabel(id, t) {
    var raw = String(id || "edited");
    return t ? t("memory.historyAction." + raw, raw) : raw;
  }
  function historyDetailText(event, t) {
    if (!event) return "";
    var code = String(event.detail_code || "");
    if (code) return t ? t("memory.historyDetail." + code, code) : code;
    return String(event.detail || "");
  }
  function catIcon(id, size) { return (ICON[id] || ICON.fact)(size || 18); }

  // ── API model (workspace-scoped) ─────────────────────────────────────
  function jsonOrThrow(r) {
    return r.json().catch(function () { return {}; }).then(function (p) {
      if (!r.ok) throw new Error(p.error || p.detail || ("HTTP " + r.status));
      return p;
    });
  }
  function api(ws) {
    var qs = "?workspace=" + encodeURIComponent(ws || "default");
    return {
      list: function () { return fetch("/api/workbench/memory" + qs).then(jsonOrThrow); },
      create: function (body) {
        return fetch("/api/workbench/memory" + qs, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).then(jsonOrThrow);
      },
      update: function (id, body) {
        return fetch("/api/workbench/memory/" + encodeURIComponent(id) + qs, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).then(jsonOrThrow);
      },
      remove: function (id) {
        return fetch("/api/workbench/memory/" + encodeURIComponent(id) + qs, { method: "DELETE" }).then(jsonOrThrow);
      },
    };
  }

  // ── small presentational pieces ──────────────────────────────────────
  function Chip(props) {
    return h("span", { className: "wb-mem-chip" + (props.tone ? " " + props.tone : "") }, props.children);
  }

  // Memory-source donut chart built from {label,count,pct} segments.
  function Donut(props) {
    var segs = (props.segments || []).filter(function (s) { return s.count > 0; });
    var segmentTotal = segs.reduce(function (a, s) { return a + s.count; }, 0);
    var displayTotal = typeof props.total === "number" ? props.total : segmentTotal;
    var R = 30, C = 2 * Math.PI * R, off = 0;
    if (!segmentTotal) {
      return h("svg", { className: "wb-mem-donut", viewBox: "0 0 80 80", width: 78, height: 78 },
        h("circle", { cx: 40, cy: 40, r: R, fill: "none", stroke: "var(--wb-line)", strokeWidth: 12 }),
        h("text", { x: 40, y: 37, textAnchor: "middle", className: "wb-mem-donut-num" }, displayTotal),
        h("text", { x: 40, y: 50, textAnchor: "middle", className: "wb-mem-donut-cap" }, props.t ? props.t("memory.itemsUnit", "items") : "items"));
    }
    var arcs = segs.map(function (s, i) {
      var len = (s.count / segmentTotal) * C;
      var el = h("circle", {
        key: i, cx: 40, cy: 40, r: R, fill: "none",
        stroke: "var(--wb-mem-" + (SOURCE_TONE[s.id] || "slate") + ")", strokeWidth: 12,
        strokeDasharray: len + " " + (C - len), strokeDashoffset: -off,
        transform: "rotate(-90 40 40)",
      });
      off += len;
      return el;
    });
    return h("svg", { className: "wb-mem-donut", viewBox: "0 0 80 80", width: 78, height: 78 },
      arcs,
      h("text", { x: 40, y: 37, textAnchor: "middle", className: "wb-mem-donut-num" }, displayTotal),
      h("text", { x: 40, y: 50, textAnchor: "middle", className: "wb-mem-donut-cap" }, props.t ? props.t("memory.itemsUnit", "items") : "items"));
  }

  function MemoryModal(props) {
    var t = props.t || useMemoryT();
    var init = props.draft || {};
    var contentState = useState(init.content || ""); var content = contentState[0]; var setContent = contentState[1];
    var catState = useState(init.category || "fact"); var category = catState[0]; var setCategory = catState[1];
    var srcState = useState(init.source || "manual"); var source = srcState[0]; var setSource = srcState[1];
    var confState = useState(init.confidence || ""); var confidence = confState[0]; var setConfidence = confState[1];
    var tagsState = useState((init.tags || []).join(", ")); var tags = tagsState[0]; var setTags = tagsState[1];
    var ref = useRef(null);
    var titleId = "wb-memory-modal-title";
    useEffect(function () { if (ref.current) ref.current.focus(); }, []);

    function submit() {
      var body = { content: content.trim(), category: category, source: source, confidence: confidence, tags: tags.split(/[,，;；]/).map(function (item) { return item.trim(); }).filter(Boolean) };
      if (!body.content) { if (ref.current) ref.current.focus(); return; }
      props.onSubmit(body);
    }

    var categories = CAT_ORDER.map(function (c) { var meta = catMeta(c, t); return { id: c, label: meta.label, tone: meta.tone }; });
    var sources = ["manual", "conversation", "knowledge", "other"].map(function (id) { return { id: id, label: sourceLabel(id, t) }; });
    var confidences = [{ id: "", label: confidenceLabel("auto", t) }, { id: "high", label: confidenceLabel("high", t) }, { id: "medium", label: confidenceLabel("medium", t) }, { id: "low", label: confidenceLabel("low", t) }];
    var label = t("memory.type", "Type");
    function onSegKey(event) {
      if (["ArrowLeft", "ArrowRight", "Home", "End"].indexOf(event.key) < 0) return;
      event.preventDefault();
      var current = categories.findIndex(function (o) { return o.id === category; });
      var next = event.key === "Home" ? 0 : event.key === "End" ? categories.length - 1 : (current + (event.key === "ArrowLeft" ? -1 : 1) + categories.length) % categories.length;
      setCategory(categories[next].id);
      var buttons = event.currentTarget.querySelectorAll("button");
      if (buttons[next]) buttons[next].focus();
    }

    return h("div", { className: "wb-mem-modal-scrim", onMouseDown: function (e) { if (e.target === e.currentTarget && !props.busy) props.onClose(); } },
      h("div", { className: "wb-mem-modal", role: "dialog", "aria-modal": "true", "aria-labelledby": titleId, onKeyDown: function (event) { if (event.key === "Escape" && !props.busy) props.onClose(); } },
        h(MemoryModalHeader, { titleId: titleId, title: props.mode === "edit" ? t("memory.edit", "Edit memory") : t("memory.new", "New memory"), closeLabel: t("common.close", "Close"), onClose: props.onClose }),
        h("div", { className: "wb-modal-body" },
          h("div", { className: "wb-modal-surface" },
            h("div", { className: "wb-modal-field" },
              h("label", { className: "wb-modal-label", htmlFor: "wb-memory-content" }, t("memory.content", "Memory content")),
              h("textarea", { id: "wb-memory-content", ref: ref, value: content, placeholder: t("memory.contentPlaceholder", "Describe this memory…"), onChange: function (e) { setContent(e.target.value); }, rows: 3 })),
            h("div", { className: "wb-modal-field" },
              h("label", { className: "wb-modal-label" }, label),
              h("div", { className: "wb-modal-seg", role: "radiogroup", "aria-label": label, onKeyDown: onSegKey }, categories.map(function (o) {
                return h("button", { key: o.id, type: "button", role: "radio", "aria-checked": category === o.id, className: category === o.id ? "on" : "", onClick: function () { setCategory(o.id); } },
                  h("i", { className: "wb-mem-seg-dot tone-" + (o.tone || "slate"), "aria-hidden": "true" }), h("span", null, o.label));
              }))),
            h(MemoryMetaSelects, { source: source, setSource: setSource, sources: sources, sourceHeading: t("memory.source", "Source"), confidence: confidence, setConfidence: setConfidence, confidences: confidences, confidenceHeading: t("memory.confidence", "Confidence") }),
            h("div", { className: "wb-modal-field" },
              h("label", { className: "wb-modal-label", htmlFor: "wb-memory-tags" }, t("memory.tags", "Tags")),
              h("input", { id: "wb-memory-tags", value: tags, placeholder: t("memory.tagsPlaceholder", "Comma-separated, e.g. preferences, communication"), onChange: function (e) { setTags(e.target.value); } })))),
        h("div", { className: "wb-modal-foot" },
          h("button", { type: "button", className: "wb-btn ghost", onClick: props.onClose, disabled: props.busy }, t("common.cancel", "Cancel")),
          h("button", { type: "button", className: "wb-btn primary", onClick: submit, disabled: props.busy || !content.trim() }, props.busy ? t("common.saving", "Saving…") : t("common.save", "Save")))));
  }

  // ── detail panel ─────────────────────────────────────────────────────
  function MetaRow(props) {
    return h("div", { className: "wb-mem-meta-row" },
      h("label", null, props.label),
      h("div", { className: "wb-mem-meta-val" }, props.children));
  }

  function detailTabIcon(id) {
    if (id === "cite") return ICON.conversation(17);
    if (id === "related") return svg({ width: 17, height: 17 }, h("path", { d: "M10 13a4.5 4.5 0 0 0 6.6.3l2.5-2.5a4.5 4.5 0 0 0-6.4-6.4l-1.4 1.4M14 11a4.5 4.5 0 0 0-6.6-.3l-2.5 2.5a4.5 4.5 0 0 0 6.4 6.4l1.4-1.4" }));
    if (id === "history") return ICON.history(17);
    return ICON.detail(17);
  }

  function memoryDetailTabs(m, related, historyEvents, t) {
    return [
      { id: "detail", label: t("memory.details", "Details"), tone: "accent", meta: catLabel(m.category, t) },
      { id: "cite", label: t("memory.citations", "Citations"), tone: "cyan", meta: m.citation_count ? String(m.citation_count) : "" },
      { id: "related", label: t("memory.related", "Related"), tone: "blue", meta: related.length ? String(related.length) : "" },
      { id: "history", label: t("memory.historyCompactTab", "History"), tone: "amber", meta: historyEvents.length ? String(historyEvents.length) : "" },
    ];
  }

  function renderMemoryAccordionSection(item, expanded, onToggle, body) {
    return h("section", { key: item.id, className: "wb-detail-accordion-item" + (expanded ? " expanded" : "") },
      h("button", { type: "button", className: "wb-detail-accordion-trigger wb-mem-detail-tab" + (expanded ? " active" : ""), "aria-expanded": expanded, onClick: onToggle },
        h("span", { className: "wb-detail-accordion-icon wb-mem-detail-tab-icon is-tone-" + item.tone }, detailTabIcon(item.id)),
        h("span", { className: "wb-detail-accordion-label" }, item.label),
        h("span", { className: "wb-detail-accordion-meta" }, item.meta || ""),
        svg({ width: 14, height: 14 }, h("path", { d: "m9 18 6-6-6-6" }))),
      h("div", { className: "wb-detail-accordion-panel wb-mem-detail-tab-panel" + (expanded ? " open" : ""), "aria-hidden": !expanded },
        h("div", { className: "wb-detail-accordion-panel-inner" }, body)));
  }

  function DetailPanel(props) {
    var hookT = useMemoryT();
    var t = props.t || hookT;
    var m = props.memory;
    var tabState = useState("detail"); var tab = tabState[0]; var setTab = tabState[1];
    useEffect(function () { setTab("detail"); }, [m ? m.id : ""]);
    if (!m) {
      return h("aside", { className: "wb-floating-detail-shell wb-mem-detail", "aria-label": t("memory.details", "Details") },
        h("div", { className: "wb-floating-detail-card wb-mem-detail-card empty" },
          h("div", { className: "wb-detail-empty-state wb-mem-detail-ph" },
            svg({ width: 34, height: 34, strokeWidth: 1.4 }, h("path", { d: "M12 3.6 14 9.4 20 11l-6 1.6L12 18l-2-5.4L4 11l6-1.6Z" })),
            h("p", null, t("memory.selectToView", "Select a memory to view details")))));
    }
    var meta = catMeta(m.category, t);
    var related = props.related || [];
    var historyEvents = (m.history || []).slice().reverse();
    var tabs = memoryDetailTabs(m, related, historyEvents, t);

    var detailBody = h("div", { className: "wb-mem-detail-scroll" },
      h("div", { className: "wb-mem-detail-hero" },
        h("span", { className: "wb-mem-ico " + meta.tone }, catIcon(m.category, 18)),
        h("p", null, m.content),
        h("div", { className: "wb-mem-hero-actions" },
          h("button", { type: "button", className: "wb-mem-iconbtn", title: t("common.edit", "Edit"), onClick: function () { props.onEdit(m); } },
            svg({ width: 15, height: 15 }, h("path", { d: "M12 20h9" }), h("path", { d: "M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z" }))))),
      h("div", { className: "wb-mem-meta" },
        MetaRow({ label: t("memory.type", "Type"), children: h(Chip, { tone: meta.tone }, catLabel(m.category, t)) }),
        MetaRow({ label: t("memory.tags", "Tags"), children: h("div", { className: "wb-mem-tagwrap" },
          (m.tags.length ? m.tags : []).map(function (t, i) { return h(Chip, { key: i }, t); }),
          h("button", { type: "button", className: "wb-mem-tag-add", title: t("memory.editTags", "Edit tags"), onClick: function () { props.onEdit(m); } }, "+")) }),
        MetaRow({ label: t("memory.source", "Source"), children: sourceLabel(m.source, t) }),
        m.stale && MetaRow({ label: t("memory.status", "Status"), children: h(Chip, { tone: "slate" }, t("memory.stale", "Outdated · not injected")) }),
        MetaRow({ label: t("memory.createdAt", "Created"), children: formatFull(m.created_at) }),
        MetaRow({ label: t("memory.updatedAt", "Updated"), children: formatFull(m.updated_at) }),
        MetaRow({ label: t("memory.confidence", "Confidence"), children: h(Chip, { tone: CONF_TONE[m.confidence] }, confidenceLabel(m.confidence, t)) }),
        MetaRow({ label: t("memory.citationCount", "Citation count"), children: String(m.citation_count) })),
      h("div", { className: "wb-mem-section" },
        h("div", { className: "wb-mem-section-head" }, t("memory.content", "Memory content")),
        h("p", { className: "wb-mem-content-full" }, m.content)),
      related.length > 0 && h("div", { className: "wb-mem-section" },
        h("div", { className: "wb-mem-section-head" }, t("memory.related", "Related memories"), h("button", { type: "button", className: "wb-mem-link", onClick: function () { setTab("related"); } }, t("memory.relatedAll", "View all ({count})", { count: related.length }))),
        related.slice(0, 3).map(function (r) {
          return h("button", { key: r.id, type: "button", className: "wb-mem-related-row", onClick: function () { props.onSelect(r.id); } },
            h("span", { className: "wb-mem-ico sm " + catMeta(r.category, t).tone }, catIcon(r.category, 13)),
            h("span", { className: "wb-mem-related-text" }, r.content),
            h("time", null, formatRel(r.updated_at, t)));
        })));

    var citeBody = h("div", { className: "wb-mem-detail-scroll" },
      h("div", { className: "wb-mem-cite-summary" }, h("b", null, m.citation_count), h("span", null, t("memory.timesCited", "times cited"))),
      (m.citations || []).length > 0
        ? h("div", { className: "wb-mem-cite-list" }, m.citations.map(function (c, i) {
            return h("div", { className: "wb-mem-cite-row", key: i },
              h("div", { className: "wb-mem-cite-row-head" },
                h("span", { className: "wb-mem-chip " + (SOURCE_TONE[c.source] || "slate") }, citationSourceLabel(c.source, t)),
                h("time", null, formatFull(c.at))),
              c.snippet && h("p", { className: "wb-mem-cite-snippet" }, c.snippet));
          }))
        : h("div", { className: "wb-mem-empty-soft" },
            svg({ width: 26, height: 26, strokeWidth: 1.5 }, h("path", { d: "M8 10h8M8 14h5" }), h("path", { d: "M21 11.4a6.9 6.9 0 0 1-9.6 6.4L6 19l1.1-4.1A6.9 6.9 0 1 1 21 11.4Z" })),
            h("p", null, t("memory.noCitations", "This memory has not been cited yet. Citations are recorded automatically when the Agent uses it in a conversation."))));

    var relatedBody = h("div", { className: "wb-mem-detail-scroll" },
      related.length === 0
        ? h("div", { className: "wb-mem-empty-soft" }, h("p", null, t("memory.noRelated", "No related memories")))
        : related.map(function (r) {
          return h("button", { key: r.id, type: "button", className: "wb-mem-related-row", onClick: function () { props.onSelect(r.id); } },
            h("span", { className: "wb-mem-ico sm " + catMeta(r.category, t).tone }, catIcon(r.category, 13)),
            h("span", { className: "wb-mem-related-text" }, r.content),
            h("time", null, formatRel(r.updated_at, t)));
        }));

    var historyBody = h("div", { className: "wb-mem-detail-scroll" },
      historyEvents.length > 0
        ? h("div", { className: "wb-mem-history" }, historyEvents.map(function (ev, i) {
            return h("div", { className: "wb-mem-history-row", key: i },
              h("span", { className: "wb-mem-dot" + (i === 0 ? "" : " muted") }),
              h("div", null,
                h("b", null, historyActionLabel(ev.action, t)),
                historyDetailText(ev, t) && h("p", { className: "wb-mem-history-detail" }, historyDetailText(ev, t)),
                h("small", null, formatFull(ev.at))));
          }))
        : h("div", { className: "wb-mem-empty-soft" }, h("p", null, t("memory.noHistory", "No edit history"))));
    var bodies = { detail: detailBody, cite: citeBody, related: relatedBody, history: historyBody };

    return h("aside", { className: "wb-floating-detail-shell wb-mem-detail", "aria-label": t("memory.details", "Details") },
      h("div", { className: "wb-floating-detail-card wb-mem-detail-card" },
        h("nav", { className: "wb-detail-accordion wb-mem-detail-tabs", "aria-label": t("memory.details", "Details") },
          h("div", { className: "wb-detail-accordion-head wb-mem-detail-nav-head" },
            h("span", null, t("memory.detailPanel", "Memory details")),
            h("button", { type: "button", className: "wb-detail-card-delete", title: t("common.delete", "Delete"), "aria-label": t("memory.delete", "Delete memory"), onClick: function () { props.onDelete(m); } },
              svg({ width: 15, height: 15 }, h("path", { d: "M4 7h16M9 7V5h6v2M6 7l1 13h10l1-13" })))),
          h("div", { className: "wb-detail-accordion-list" }, tabs.map(function (item) {
            var expanded = tab === item.id;
            return renderMemoryAccordionSection(item, expanded, function () { setTab(expanded ? "" : item.id); }, bodies[item.id]);
          }))),
        h(MemoryDetailQuickDock, {
          memory: m, busy: props.busy, t: t,
          onEdit: props.onEdit, onToggleStale: props.onToggleStale,
        })));
  }

  function MemoryDetailQuickDock(props) {
    var m = props.memory;
    var t = props.t;
    var staleTitle = m.stale
      ? t("memory.restoreTitle", "Restore it to inject into the Agent again")
      : t("memory.staleTitle", "Outdated memories are no longer injected into the Agent, but remain in the record");
    return h("div", { className: "wb-detail-quick-dock", role: "group", "aria-label": t("workbenchChat.quickActions", "Quick actions") },
      h("div", { className: "wb-detail-quick-dock-head" },
        h("span", null, t("workbenchChat.quickActions", "Quick actions"))),
      h("div", { className: "wb-detail-quick-dock-row" },
        h("button", { type: "button", className: "wb-detail-quick-dock-btn", onClick: function () { props.onEdit(m); } },
          h("span", { className: "wb-detail-quick-dock-ico", "aria-hidden": "true" },
            svg({ width: 14, height: 14, strokeWidth: 1.9 }, h("path", { d: "m4 16 1-4 8.5-8.5a2.1 2.1 0 0 1 3 3L8 15l-4 1Z" }))),
          h("span", { className: "wb-detail-quick-dock-label" }, t("memory.edit", "Edit memory"))),
        h("button", {
          type: "button",
          className: "wb-detail-quick-dock-btn",
          disabled: props.busy,
          title: staleTitle,
          onClick: function () { props.onToggleStale(m); },
        },
          h("span", { className: "wb-detail-quick-dock-ico", "aria-hidden": "true" },
            svg({ width: 14, height: 14, strokeWidth: 1.9 }, h("path", { d: "M20 12a8 8 0 1 1-2.3-5.7M20 4v6h-6" }))),
          h("span", { className: "wb-detail-quick-dock-label" }, m.stale ? t("memory.restore", "Restore") : t("memory.markStale", "Mark outdated")))));
  }

  // ── main page ────────────────────────────────────────────────────────
  function WorkbenchMemoryPage(props) {
    var project = props && props.project;
    var active = !props || props.active !== false;
    var workspace = (project && (project.id || project.dataKey)) || "default";
    // Both memory and learning use the canonical Workbench project id.
    var learningProject = (project && project.id) || workspace;
    var t = useMemoryT();
    var dataStore = workbenchServices.data();
    dataStore.useVersion();
    var pluginModules = Array.isArray(dataStore.state.pluginModules) ? dataStore.state.pluginModules : [];
    var skillsEnabled = pluginModules.indexOf("skills") >= 0;

    var payloadState = useState(null); var payload = payloadState[0]; var setPayload = payloadState[1];
    var loadState = useState(true); var loading = loadState[0]; var setLoading = loadState[1];
    var errState = useState(""); var error = errState[0]; var setError = errState[1];
    var queryState = useState(""); var query = queryState[0]; var setQuery = queryState[1];
    var catState = useState("all"); var activeCat = catState[0]; var setActiveCat = catState[1];
    var srcState = useState(""); var sourceFilter = srcState[0]; var setSourceFilter = srcState[1];
    var sortState = useState("updated"); var sortKey = sortState[0]; var setSortKey = sortState[1];
    var selState = useState(""); var selectedId = selState[0]; var setSelectedId = selState[1];
    var panelState = useState(""); var activePanel = panelState[0]; var setActivePanel = panelState[1];
    var menuState = useState(""); var menu = menuState[0]; var setMenu = menuState[1]; // "type" | "source" | "sort"
    var contextState = useState(null); var contextMenu = contextState[0]; var setContextMenu = contextState[1];
    var modalState = useState(null); var modal = modalState[0]; var setModal = modalState[1];
    var busyState = useState(false); var busy = busyState[0]; var setBusy = busyState[1];
    var workspaceRef = useRef(workspace); workspaceRef.current = workspace;
    var pendingMemorySelectionRef = useRef(null);
    if (!pendingMemorySelectionRef.current) pendingMemorySelectionRef.current = createPendingMemorySelection(workbenchServices.navigation(), workspaceRef, function (id) { setSelectedId(id); setActivePanel(""); });
    var pendingMemorySelection = pendingMemorySelectionRef.current;
    var learningActive = skillsEnabled && activePanel === "learning";

    var client = useMemo(function () { return api(workspace); }, [workspace]);

    useEffect(function () {
      if (!contextMenu) return undefined;
      function close() { setContextMenu(null); }
      function onKeyDown(event) { if (event.key === "Escape") close(); }
      window.addEventListener("resize", close);
      window.addEventListener("scroll", close, true);
      document.addEventListener("keydown", onKeyDown);
      return function () {
        window.removeEventListener("resize", close);
        window.removeEventListener("scroll", close, true);
        document.removeEventListener("keydown", onKeyDown);
      };
    }, [!!contextMenu]);

    function load(options) {
      var opts = options || {};
      var requestedWorkspace = workspace;
      var cached = memoryPageCache.payloads[requestedWorkspace];
      if (!opts.background && workspaceRef.current === requestedWorkspace) setLoading(true);
      if (workspaceRef.current === requestedWorkspace) setError("");
      return fetchMemoryPayload(requestedWorkspace, client)
        .then(function (p) {
          if (workspaceRef.current === requestedWorkspace) setPayload(p);
          return p;
        })
        .catch(function (e) {
          if (workspaceRef.current === requestedWorkspace) {
            setError(e.message || String(e));
            if (!cached) setPayload({ memories: [], categories: [], sources: [], overview: {} });
          }
          return null;
        })
        .finally(function () { if (workspaceRef.current === requestedWorkspace) setLoading(false); });
    }
    function applyPendingMemorySelection() {
      pendingMemorySelection.apply();
    }

    useEffect(function () {
      var cachedPayload = memoryPageCache.payloads[workspace];
      setPayload(cachedPayload ? cachedPayload.value : null);
      setLoading(!cachedPayload);
      setSelectedId("");
      setActivePanel("");
      pendingMemorySelection.reset();
      setActiveCat("all");
      setSourceFilter("");
    }, [workspace, learningProject]);

    useEffect(function () {
      if (!active) return;
      var cached = memoryPageCache.payloads[workspace];
      pendingMemorySelection.capture();
      load({ background: !!cached }).then(applyPendingMemorySelection);
    }, [workspace, active]);

    // Cached data paints immediately, then focus/visibility and runtime events
    // revalidate it. Pending-request dedupe keeps event bursts to one request.
    useEffect(function () {
      if (!active) return undefined;
      var refreshTimer = null;
      function refreshSoon() {
        if (document.hidden) return;
        if (refreshTimer) clearTimeout(refreshTimer);
        refreshTimer = setTimeout(function () {
          refreshTimer = null;
          load({ background: true });
        }, 250);
      }
      function onVisibility() { if (!document.hidden) refreshSoon(); }
      function onRuntimeEvent(event) {
        if (!event) return;
        if (["tool_call", "assistant_message", "chat_message", "session_update", "goal_loop_update"].indexOf(event.type) >= 0) refreshSoon();
      }
      window.addEventListener("focus", refreshSoon);
      document.addEventListener("visibilitychange", onVisibility);
      var unsubscribe = workbenchServices.events().subscribe(onRuntimeEvent);
      return function () {
        if (refreshTimer) clearTimeout(refreshTimer);
        window.removeEventListener("focus", refreshSoon);
        document.removeEventListener("visibilitychange", onVisibility);
        unsubscribe();
      };
    }, [workspace, active]);

    // Listen for search-navigation events while already mounted.
    useEffect(function () {
      function onNavigate(event) {
        var detail = event && event.detail;
        if (!detail || detail.type !== "memory") return;
        pendingMemorySelection.captureAndApply(detail);
      }
      window.addEventListener("cyrene:workbench-navigate", onNavigate);
      return function () { window.removeEventListener("cyrene:workbench-navigate", onNavigate); };
    }, []);
    useEffect(function () {
      if (!skillsEnabled && activePanel === "learning") setActivePanel("");
    }, [skillsEnabled]);

    var memories = (payload && payload.memories) || [];
    var categories = (payload && payload.categories) || [];
    var sources = (payload && payload.sources) || [];
    var overview = (payload && payload.overview) || {};

    var visible = useMemo(function () {
      var q = query.trim().toLowerCase();
      var list = memories.filter(function (m) {
        if (activeCat !== "all" && m.category !== activeCat) return false;
        if (sourceFilter && m.source !== sourceFilter) return false;
        if (!q) return true;
        return (m.content + " " + (m.tags || []).join(" ")).toLowerCase().indexOf(q) >= 0;
      });
      list.sort(function (a, b) {
        if (sortKey === "created") return String(b.created_at).localeCompare(String(a.created_at));
        if (sortKey === "citations") return (b.citation_count || 0) - (a.citation_count || 0);
        return String(b.updated_at).localeCompare(String(a.updated_at));
      });
      return list;
    }, [memories, query, activeCat, sourceFilter, sortKey]);

    var selected = selectedId ? memories.find(function (m) { return m.id === selectedId; }) || null : null;
    var related = useMemo(function () {
      if (!selected) return [];
      var selTags = (selected.tags || []).map(function (t) { return String(t).toLowerCase(); });
      var stopRe = /[\s,，。.;；、！？!?()\[\]{}「」""'']+/;
      var selWords = (selected.content || "").toLowerCase().split(stopRe).filter(function (w) { return w.length >= 2; });
      return memories
        .filter(function (m) { return m.id !== selected.id; })
        .map(function (m) {
          var score = 0;
          // Same category is a mild signal.
          if (m.category === selected.category) score += 1;
          // Shared tags are the strongest signal.
          var mTags = (m.tags || []).map(function (t) { return String(t).toLowerCase(); });
          for (var i = 0; i < mTags.length; i++) {
            if (selTags.indexOf(mTags[i]) >= 0) score += 3;
          }
          // Same source is a weak tiebreaker.
          if (m.source === selected.source) score += 0.5;
          // Content word overlap (capped so a long doc doesn't dominate).
          var mWords = (m.content || "").toLowerCase().split(stopRe).filter(function (w) { return w.length >= 2; });
          var shared = 0;
          for (var j = 0; j < mWords.length && shared < 5; j++) {
            if (selWords.indexOf(mWords[j]) >= 0) shared++;
          }
          score += shared;
          return { m: m, score: score };
        })
        .filter(function (r) { return r.score > 0; })
        .sort(function (a, b) { return b.score - a.score; })
        .slice(0, 8)
        .map(function (r) { return r.m; });
    }, [selected, memories]);

    function applyPayload(p) {
      memoryPageCache.payloads[workspace] = { value: p, updatedAt: Date.now() };
      if (workspaceRef.current === workspace) setPayload(p);
      return p;
    }
    function handleCreate(body) {
      setBusy(true);
      client.create(body)
        .then(function (p) { applyPayload(p); setModal(null); setActivePanel(""); if (p && p.id) setSelectedId(p.id); })
        .catch(function (e) { setError(e.message || String(e)); })
        .finally(function () { setBusy(false); });
    }
    function handleEditSubmit(id, body) {
      setBusy(true);
      client.update(id, body)
        .then(function (p) { applyPayload(p); setModal(null); })
        .catch(function (e) { setError(e.message || String(e)); })
        .finally(function () { setBusy(false); });
    }
    function handleDelete(m) {
      workbenchServices.feedback().confirmModal({ body: t("memory.deleteConfirm", "Delete this memory? This cannot be undone."), confirmLabel: t("common.delete", "Delete"), danger: true }).then(function (ok) {
        if (!ok) return;
        client.remove(m.id)
          .then(function (p) { applyPayload(p); if (selectedId === m.id) setSelectedId(""); })
          .catch(function (e) { setError(e.message || String(e)); });
      });
    }
    // Retire / revive a memory: stale entries stay listed but are no longer
    // injected into agent runs.
    function handleToggleStale(m) {
      setBusy(true);
      client.update(m.id, { stale: !m.stale })
        .then(applyPayload)
        .catch(function (e) { setError(e.message || String(e)); })
        .finally(function () { setBusy(false); });
    }
    function openEdit(m) {
      setModal({ mode: "edit", id: m.id, draft: { content: m.content, category: m.category, source: m.source, confidence: m.confidence, tags: m.tags } });
    }
    function openMemoryContextMenu(m, event) {
      event.preventDefault();
      event.stopPropagation();
      setMenu("");
      setContextMenu({
        memory: m,
        left: Math.max(8, Math.min(event.clientX, window.innerWidth - 220 - 8)),
        top: Math.max(8, Math.min(event.clientY, window.innerHeight - 140 - 8)),
      });
    }

    if (!project) {
      return h("section", { className: "wb-mem-page" },
        h("div", { className: "wb-mem-empty" }, t("memory.selectProject", "Select a project to view its memory.")));
    }

    var typeOptions = [{ id: "all", label: t("memory.allTypes", "All types") }].concat(CAT_ORDER.map(function (c) { return { id: c, label: catLabel(c, t) }; }));
    var sourceOptions = [{ id: "", label: t("memory.allSources", "All sources") }, { id: "conversation", label: sourceLabel("conversation", t) }, { id: "knowledge", label: sourceLabel("knowledge", t) }, { id: "manual", label: sourceLabel("manual", t) }, { id: "agent", label: sourceLabel("agent", t) }, { id: "other", label: sourceLabel("other", t) }];
    var sortOptions = [{ id: "updated", label: t("memory.sortUpdated", "Recently updated") }, { id: "created", label: t("memory.sortCreated", "Recently created") }, { id: "citations", label: t("memory.sortCitations", "Most cited") }];
    function curLabel(opts, val) { for (var i = 0; i < opts.length; i++) if (opts[i].id === val) return opts[i].label; return opts[0].label; }

    // ── category rail ──
    var rail = h("aside", { className: "wb-mem-rail workbench-integrated-rail" + (props.sidebarCollapsed ? " is-collapsed" : "") },
      h("div", { className: "wb-mem-rail-head workbench-integrated-rail-head" },
        h("b", null, t("memory.title", "Memory")),
        h("div", { className: "workbench-integrated-rail-actions" },
          props.onEditProjectMemory && !props.sidebarCollapsed && h("button", {
            type: "button",
            "data-tour": "project_memory",
            className: "wb-mem-project-memory-btn",
            onClick: props.onEditProjectMemory,
            title: t("memory.editProjectMemory", "Edit project memory"),
            "aria-label": t("memory.editProjectMemory", "Edit project memory"),
          }, h("span", null, t("workbenchChat.projectMemory", "Project memory"))),
          props.collapseControl)),
      h("div", { className: "wb-mem-rail-scroll workbench-integrated-rail-body" },
      h("div", { className: "wb-mem-cats" },
        categories.map(function (c) {
          var meta = c.id === "all" ? { tone: "accent" } : catMeta(c.id);
          return h("button", { key: c.id, type: "button", className: "wb-mem-cat" + (!activePanel && activeCat === c.id ? " active" : ""), onClick: function () { setActivePanel(""); setActiveCat(c.id); } },
            h("span", { className: "wb-mem-cat-ico " + meta.tone }, c.id === "all" ? ICON.all(15) : catIcon(c.id, 15)),
            h("span", { className: "wb-mem-cat-label" }, c.id === "all" ? t("memory.allTypes", "All types") : catLabel(c.id, t)),
            h("span", { className: "wb-mem-cat-count" }, c.count));
        }),
        skillsEnabled && h("button", { type: "button", className: "wb-mem-cat" + (learningActive ? " active" : ""), onClick: function () { setActivePanel("learning"); setSelectedId(""); } },
          h("span", { className: "wb-mem-cat-ico blue" }, ICON.learning(15)),
          h("span", { className: "wb-mem-cat-label" }, t("memory.learningNav", "Skill learning")),
          h("span", { className: "wb-mem-cat-count" }, "›"))),
      h("div", { className: "wb-mem-card" },
        h("div", { className: "wb-mem-card-head" }, t("memory.sources", "Memory sources")),
        h("div", { className: "wb-mem-source-body" },
          h(Donut, { segments: sources, total: overview.total || 0, t: t }),
          h("div", { className: "wb-mem-source-legend" }, sources.map(function (s) {
            return h("div", { key: s.id, className: "wb-mem-legend-row" },
              h("span", { className: "wb-mem-legend-dot " + (SOURCE_TONE[s.id] || "slate") }),
              h("span", { className: "wb-mem-legend-label" }, sourceLabel(s.id, t)),
              h("span", { className: "wb-mem-legend-pct" }, s.pct + "%"));
          })),
          h("div", { className: "wb-mem-source-overview" },
            h("div", { className: "wb-mem-ov-row" }, h("span", null, t("memory.recentAdded", "Recently added")), h("b", null, overview.recent_added || 0)),
            h("div", { className: "wb-mem-ov-row" }, h("span", null, t("memory.citations", "Citations")), h("b", null, overview.total_citations || 0)),
            h("div", { className: "wb-mem-ov-row" }, h("span", null, t("memory.lastUpdated", "Last updated")), h("b", null, formatRel(overview.last_updated, t))))))),
      props.moduleDock);

    // ── memory card list ──
    function card(m) {
      var meta = catMeta(m.category, t);
      return h("button", {
        key: m.id,
        type: "button",
        "data-cyrene-context-menu": "true",
        className: "wb-mem-item" + (!activePanel && selectedId === m.id ? " active" : "") + (m.stale ? " stale" : ""),
        onClick: function () { setActivePanel(""); setSelectedId(m.id); },
        onContextMenu: function (event) { openMemoryContextMenu(m, event); },
      },
        h("span", { className: "wb-mem-ico " + meta.tone }, catIcon(m.category, 17)),
        h("div", { className: "wb-mem-item-body" },
          h("div", { className: "wb-mem-item-top" },
            h("p", { className: "wb-mem-item-text" }, m.content),
            h("time", null, formatRel(m.updated_at, t))),
          h("div", { className: "wb-mem-item-tags" },
            h(Chip, { tone: meta.tone }, catLabel(m.category, t)),
            (m.tags || []).slice(0, 2).map(function (t, i) { return h(Chip, { key: i }, t); }),
            h(Chip, { tone: "ghost" }, sourceLabel(m.source, t)))));
    }

    var main = h("div", { className: "wb-mem-main" },
      h(MemoryCommandIsland, {
        t: t, query: query, onQuery: setQuery,
        searchPlaceholder: t("memory.searchCountPlaceholder", "Search {count} memories…", { count: visible.length }),
        menu: menu, onMenu: setMenu,
        typeLabel: curLabel(typeOptions, activeCat), typeOptions: typeOptions, activeCat: activeCat,
        onCat: function (value) { setActivePanel(""); setActiveCat(value); },
        sourceLabel: curLabel(sourceOptions, sourceFilter), sourceOptions: sourceOptions, sourceFilter: sourceFilter,
        onSource: setSourceFilter,
        sortLabel: curLabel(sortOptions, sortKey), sortOptions: sortOptions, sortKey: sortKey,
        onSort: setSortKey,
        onCreate: function () { setModal({ mode: "create", draft: {} }); },
      }),
      error && h("div", { className: "wb-mem-error" }, error, h("button", { type: "button", className: "wb-btn ghost", onClick: function () { openDoctor({ project_id: learningProject }); } }, t("doctor.title"))),
      h("div", { className: "wb-mem-list-col" },
        h("div", { className: "wb-mem-scroll" },
          loading
            ? h("div", { className: "wb-mem-empty" }, t("memory.loading", "Loading memory…"))
            : visible.length === 0
              ? h("div", { className: "wb-mem-empty" },
                h("div", { className: "wb-mem-empty-icon" }, ICON.all(38)),
                h("p", null, query || activeCat !== "all" || sourceFilter ? t("memory.noMatch", "No matching memories.") : t("memory.empty", "No memories yet.")),
                h("button", { type: "button", className: "wb-btn primary", onClick: function () { setModal({ mode: "create", draft: {} }); } }, t("memory.createFirst", "Create the first memory")))
              : h("div", { className: "wb-mem-list" }, visible.map(card)))));

    return h("section", { className: "wb-mem-page" + (learningActive ? " learning-active" : "") },
      rail,
      learningActive
        ? h(SkillLearningWorkspace, {
            projectId: learningProject,
            onExit: function () { setActivePanel(""); },
          })
        : h(React.Fragment, null,
            main,
            h(DetailPanel, {
              memory: selected, related: related, busy: busy,
              t: t,
              onSelect: setSelectedId,
              onEdit: openEdit,
              onDelete: handleDelete,
              onToggleStale: handleToggleStale,
            })),
      menu && h("div", { className: "wb-mem-scrim", onClick: function () { setMenu(""); } }),
      contextMenu && h("div", { className: "wb-item-context-layer" },
        h("div", { className: "wb-item-context-scrim", onPointerDown: function () { setContextMenu(null); } }),
        h("div", {
          className: "wb-item-context-menu",
          role: "menu",
          "aria-label": contextMenu.memory.content,
          style: { left: contextMenu.left + "px", top: contextMenu.top + "px" },
          onContextMenu: function (event) { event.preventDefault(); },
        },
          h("button", { type: "button", role: "menuitem", onClick: function () { var m = contextMenu.memory; setContextMenu(null); openEdit(m); } },
            svg({ width: 15, height: 15 }, h("path", { d: "m4 16 1-4 8.5-8.5a2.1 2.1 0 0 1 3 3L8 15l-4 1Z" })), t("memory.edit", "Edit memory")),
          h("button", { type: "button", role: "menuitem", onClick: function () { var m = contextMenu.memory; setContextMenu(null); handleToggleStale(m); } },
            svg({ width: 15, height: 15 }, h("path", { d: "M20 12a8 8 0 1 1-2.3-5.7M20 4v6h-6" })), contextMenu.memory.stale ? t("memory.restore", "Restore") : t("memory.markStale", "Mark outdated")),
          h("div", { className: "wb-item-context-separator" }),
          h("button", { type: "button", role: "menuitem", className: "danger", onClick: function () { var m = contextMenu.memory; setContextMenu(null); handleDelete(m); } },
            svg({ width: 15, height: 15 }, h("path", { d: "M4 7h16M9 7V4h6v3m3 0-1 13H7L6 7m4 4v5m4-5v5" })), t("memory.delete", "Delete memory"))
        )),
      modal && h(MemoryModal, {
        mode: modal.mode, draft: modal.draft, busy: busy, t: t,
        onClose: function () { setModal(null); },
        onSubmit: function (body) { if (modal.mode === "edit") handleEditSubmit(modal.id, body); else handleCreate(body); },
      }));
  }

  __exportedMemoryPage = WorkbenchMemoryPage;
  if (!window.CyreneUI.has("memory")) {
    window.CyreneUI.memory = window.CyreneUI.register("memory", {
      Page: WorkbenchMemoryPage,
    });
  }
})();
var __exportedMemoryPage;
export default __exportedMemoryPage;
