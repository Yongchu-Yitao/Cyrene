import { WbModalHeader } from "../../shared/feedback/modal-parts.jsx"

// Presentational header and field-group helpers for Knowledge Library modals.
var h = React.createElement;

var ITEM_TYPES = ["document", "webpage", "journalArticle", "conferencePaper", "book", "thesis", "report"];

function BadgeIcon(props) {
  if (props.kind === "folder") {
    return h("svg", {
      viewBox: "0 0 24 24", width: 16, height: 16, fill: "none",
      stroke: "currentColor", strokeWidth: 1.9, strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": "true",
    }, h("path", { d: "M3 7a2 2 0 0 1 2-2h4.6l2 2H19a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z" }));
  }
  return h("svg", {
    viewBox: "0 0 24 24", width: 16, height: 16, fill: "none",
    stroke: "currentColor", strokeWidth: 1.9, strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": "true",
  },
  h("path", { d: "M4.5 19.5A2.5 2.5 0 0 1 7 17h12.5V4a1.5 1.5 0 0 0-1.5-1.5H7A2.5 2.5 0 0 0 4.5 5Z" }),
  h("path", { d: "M4.5 19.5A2.5 2.5 0 0 0 7 22h12.5v-5" }));
}

export function LibraryModalHeader(props) {
  return h(WbModalHeader, {
    as: "header",
    titleTag: "h2",
    titleId: props.titleId,
    title: props.title,
    subtitle: props.subtitle,
    tone: "green",
    icon: h(BadgeIcon, { kind: props.kind }),
    closeLabel: props.closeLabel,
    onClose: props.onClose,
  });
}

export function ManualItemFields(props) {
  var L = props.L;
  var form = props.form;
  var field = props.onField;
  return h("div", { className: "wb-modal-body" },
    h("div", { className: "wb-modal-surface" },
      h("label", { className: "wb-modal-field" },
        h("span", null, L("library.titleField", "Title")),
        h("input", {
          required: true, autoFocus: true, value: form.title,
          onChange: function (e) { field("title", e.target.value); },
          placeholder: L("library.titlePlaceholder", "Knowledge title"),
        })),
      h("label", { className: "wb-modal-field" },
        h("span", null, L("library.authorsOrContributors", "Authors or contributors")),
        h("input", {
          value: form.authors,
          onChange: function (e) { field("authors", e.target.value); },
          placeholder: L("library.authorsSemicolonPlaceholder", "Separate multiple people with semicolons"),
        })),
      h("div", { className: "wb-modal-grid-2" },
        h("label", { className: "wb-modal-field" },
          h("span", null, L("library.itemType", "Item type")),
          h("select", { value: form.item_type, onChange: function (e) { field("item_type", e.target.value); } },
            ITEM_TYPES.map(function (type) { return h("option", { key: type, value: type }, props.itemTypeLabel(type)); }))),
        h("label", { className: "wb-modal-field" },
          h("span", null, L("library.year", "Year")),
          h("input", { type: "number", min: 0, max: 9999, value: form.year, onChange: function (e) { field("year", e.target.value); } }))),
      h("div", { className: "wb-modal-grid-2" },
        h("label", { className: "wb-modal-field" },
          h("span", null, L("library.sourceField", "Source")),
          h("input", {
            value: form.venue,
            onChange: function (e) { field("venue", e.target.value); },
            placeholder: L("library.sourcePlaceholder", "Website, publication, or another source"),
          })),
        h("label", { className: "wb-modal-field" },
          h("span", null, "DOI"),
          h("input", { value: form.doi, onChange: function (e) { field("doi", e.target.value); }, placeholder: "10.xxxx/xxxxx" }))),
      h("label", { className: "wb-modal-field" },
        h("span", null, L("library.sourceLink", "Source link")),
        h("input", { type: "url", value: form.url, onChange: function (e) { field("url", e.target.value); }, placeholder: "https://…" }))));
}
