import { WbModalHeader } from "../../shared/feedback/modal-parts.jsx"

// Presentational subcomponents for the Schedule create/edit modal.
var h = React.createElement;

function ScheduleBadgeIcon(props) {
  if (props.formKind === "task") {
    return h("svg", {
      viewBox: "0 0 24 24", width: 16, height: 16, fill: "none",
      stroke: "currentColor", strokeWidth: 1.9, strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": "true",
    }, h("circle", { cx: 12, cy: 12, r: 8.5 }), h("path", { d: "M12 7.5V12l3 2" }));
  }
  return h("svg", {
    viewBox: "0 0 24 24", width: 16, height: 16, fill: "none",
    stroke: "currentColor", strokeWidth: 1.9, strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": "true",
  }, h("rect", { x: 3.5, y: 5, width: 17, height: 15.5, rx: 2.5 }), h("path", { d: "M3.5 9.5h17M8 3v4M16 3v4" }));
}

export function ScheduleModalHeader(props) {
  return h(WbModalHeader, {
    titleId: props.titleId,
    title: props.title,
    tone: props.formKind === "task" ? "amber" : "blue",
    icon: h(ScheduleBadgeIcon, { formKind: props.formKind }),
    closeLabel: props.closeTitle,
    onClose: props.onClose,
  });
}

export function ScheduleKindSwitch(props) {
  var T = props.T;
  return h("div", { className: "wb-modal-seg", role: "tablist", "aria-label": T("schedule.addType") },
    h("button", {
      type: "button", role: "tab", "aria-selected": props.formKind === "entity",
      className: props.formKind === "entity" ? "on" : "",
      onClick: function () { props.onChange("entity"); },
    }, T("schedule.event")),
    h("button", {
      type: "button", role: "tab", "aria-selected": props.formKind === "task",
      className: props.formKind === "task" ? "on" : "",
      onClick: function () { props.onChange("task"); },
    }, T("schedule.scheduledTask")));
}

export function ScheduleEntityFields(props) {
  var T = props.T;
  var statuses = [
    { id: "pending", labelKey: "status.pending" },
    { id: "active", labelKey: "status.running" },
    { id: "done", labelKey: "status.done" },
  ];
  return h(React.Fragment, null,
    h("div", { className: "wb-modal-grid-2" },
      h("label", { className: "wb-modal-field" },
        h("span", null, T("schedule.date")),
        h("input", { type: "date", value: props.entityDate, onChange: function (e) { props.setEntityDate(e.target.value); } })),
      h("label", { className: "wb-modal-field" },
        h("span", null, T("schedule.taskPriority")),
        h("select", { value: props.entityPriority, onChange: function (e) { props.setEntityPriority(e.target.value); } },
          h("option", { value: "high" }, T("priority.high")),
          h("option", { value: "medium" }, T("priority.medium")),
          h("option", { value: "low" }, T("priority.low"))))),
    h("div", { className: "wb-modal-field" },
      h("span", null, T("workbenchChat.statusLabel")),
      h("div", { className: "wb-modal-seg", role: "radiogroup", "aria-label": T("workbenchChat.statusLabel") },
        statuses.map(function (it) {
          return h("button", {
            key: it.id, type: "button", role: "radio", "aria-checked": props.entityStatus === it.id,
            className: props.entityStatus === it.id ? "on" : "",
            onClick: function () { props.setEntityStatus(it.id); },
          }, T(it.labelKey));
        }))),
    h("label", { className: "wb-modal-field" },
      h("span", null, T("schedule.note")),
      h("textarea", {
        value: props.note, rows: 3, placeholder: T("schedule.notePlaceholder"),
        onChange: function (e) { props.setNote(e.target.value); },
      })));
}

export function ScheduleTaskFields(props) {
  var T = props.T;
  var repeatSelect = h("label", { className: "wb-modal-field" },
    h("span", null, T("schedule.repeat")),
    h("select", { value: props.repeat, onChange: function (e) { props.setRepeat(e.target.value); } },
      props.repeats.map(function (r) {
        return h("option", { key: r.id, value: r.id }, T(r.labelKey));
      })));

  return h(React.Fragment, null,
    h("div", { className: "wb-modal-field" },
      h("span", null, T("schedule.actionType")),
      h("div", { className: "wb-modal-seg", role: "radiogroup", "aria-label": T("schedule.actionType") },
        h("button", {
          type: "button", role: "radio", "aria-checked": props.actionType === "message",
          className: props.actionType === "message" ? "on" : "",
          onClick: function () { props.setActionType("message"); },
        }, T("schedule.actionType.message")),
        h("button", {
          type: "button", role: "radio", "aria-checked": props.actionType === "agent_task",
          className: props.actionType === "agent_task" ? "on" : "",
          onClick: function () { props.setActionType("agent_task"); },
        }, T("schedule.actionType.agentTask")))),
    props.showStart
      ? h("div", { className: "wb-modal-grid-2" },
        h("label", { className: "wb-modal-field" },
          h("span", null, props.repeat === "none" ? T("schedule.time") : T("schedule.firstTime")),
          h("input", { type: "datetime-local", value: props.startVal, onChange: function (e) { props.setStartVal(e.target.value); } })),
        repeatSelect)
      : repeatSelect,
    props.repeat === "interval" && h("label", { className: "wb-modal-field" },
      h("span", null, T("schedule.interval")),
      h("div", { className: "wb-sched-inline" },
        h("input", { type: "number", min: 1, value: props.ivVal, onChange: function (e) { props.setIvVal(e.target.value); } }),
        h("select", { value: props.ivUnit, onChange: function (e) { props.setIvUnit(e.target.value); } },
          h("option", { value: "m" }, T("schedule.unit.minutes")),
          h("option", { value: "h" }, T("schedule.unit.hours")),
          h("option", { value: "d" }, T("schedule.unit.days"))))),
    props.repeat === "cron" && h("label", { className: "wb-modal-field" },
      h("span", null, T("schedule.cronExpression")),
      h("input", {
        type: "text", value: props.cronText, placeholder: T("schedule.cronPlaceholder"),
        onChange: function (e) { props.setCronText(e.target.value); },
      })));
}

export function ScheduleModalFooter(props) {
  return h("div", { className: "wb-modal-foot is-between" },
    props.err
      ? h("div", { className: "wb-create-error-inline", role: "alert", title: props.err }, props.err)
      : null,
    h("div", { className: "wb-modal-foot-actions" },
      h("button", { type: "button", className: "wb-btn ghost", onClick: props.onClose, disabled: props.saving }, props.cancelLabel),
      h("button", { type: "button", className: "wb-btn primary", onClick: props.onSubmit, disabled: props.disabled }, props.submitLabel)));
}
