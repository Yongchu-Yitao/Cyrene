import { WbModalHeader } from "../../shared/feedback/modal-parts.jsx"

// Presentational header/select helpers for MemoryModal.
var h = React.createElement;

function MemoryBadgeIcon() {
  return h("svg", {
    viewBox: "0 0 24 24", width: 16, height: 16, fill: "none",
    stroke: "currentColor", strokeWidth: 1.9, strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": "true",
  },
  h("path", { d: "M9.5 4.5a3.5 3.5 0 0 0-3.4 4.3A3.5 3.5 0 0 0 5 15.2a3.5 3.5 0 0 0 4.5 4.3V4.5Z" }),
  h("path", { d: "M14.5 4.5a3.5 3.5 0 0 1 3.4 4.3 3.5 3.5 0 0 1 1.1 6.4 3.5 3.5 0 0 1-4.5 4.3V4.5Z" }),
  h("path", { d: "M9.5 9.5h5M9.5 14.5h5" }));
}

export function MemoryModalHeader(props) {
  return h(WbModalHeader, {
    titleId: props.titleId,
    title: props.title,
    tone: "violet",
    icon: h(MemoryBadgeIcon),
    closeLabel: props.closeLabel,
    onClose: props.onClose,
  });
}

export function MemoryMetaSelects(props) {
  return h("div", { className: "wb-modal-grid-2" },
    h("div", { className: "wb-modal-field" },
      h("label", { className: "wb-modal-label", htmlFor: "wb-memory-source" }, props.sourceHeading),
      h("select", { id: "wb-memory-source", value: props.source, onChange: function (e) { props.setSource(e.target.value); } },
        props.sources.map(function (o) { return h("option", { key: o.id, value: o.id }, o.label); }))),
    h("div", { className: "wb-modal-field" },
      h("label", { className: "wb-modal-label", htmlFor: "wb-memory-confidence" }, props.confidenceHeading),
      h("select", { id: "wb-memory-confidence", value: props.confidence, onChange: function (e) { props.setConfidence(e.target.value); } },
        props.confidences.map(function (o) { return h("option", { key: o.id || "auto", value: o.id }, o.label); }))));
}
