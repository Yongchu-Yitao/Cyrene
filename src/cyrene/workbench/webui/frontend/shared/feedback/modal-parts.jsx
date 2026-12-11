import { feedbackCloseIcon } from "./icons.jsx"

var h = React.createElement;

/**
 * Shared floating-modal header primitive:
 * semantic badge + title (+ optional subtitle) + soft close button.
 */
export function WbModalHeader(props) {
  var tag = props.as || "div";
  var titleTag = props.titleTag || "b";
  var badgeClass = "wb-modal-badge" + (props.tone ? " is-" + props.tone : "");
  return h(tag, { className: "wb-modal-head" + (props.className ? " " + props.className : "") },
    h("div", { className: "wb-modal-head-main" },
      props.icon ? h("span", { className: badgeClass, "aria-hidden": "true" }, props.icon) : null,
      h("div", { className: "wb-modal-title-wrap" },
        h(titleTag, { id: props.titleId, className: "wb-modal-title" }, props.title),
        props.subtitle ? h("p", { className: "wb-modal-subtitle" }, props.subtitle) : null)),
    props.onClose ? h("button", {
      type: "button",
      className: "wb-modal-close",
      disabled: !!props.closeDisabled,
      onClick: props.onClose,
      title: props.closeLabel,
      "aria-label": props.closeLabel,
    }, feedbackCloseIcon(14)) : null);
}
