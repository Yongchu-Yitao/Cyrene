import { WBC_ICONS } from "../../workbench-chat.jsx"

function WbcResourceListRow({
  ariaLabel,
  buttonTitle,
  className,
  contextMenu,
  detail,
  detailTitle,
  draggable,
  icon,
  iconAdornment,
  iconTone,
  label,
  onClick,
  onContextMenu,
  onDragStart,
}) {
  return (
    <button
      type="button"
      className={"wbc-artifact-list-row" + (className ? " " + className : "")}
      aria-label={ariaLabel}
      data-cyrene-context-menu={contextMenu || onContextMenu ? "true" : undefined}
      draggable={draggable || undefined}
      onClick={onClick}
      onContextMenu={onContextMenu}
      onDragStart={onDragStart}
      title={buttonTitle}
    >
      <span className={"wbc-artifact-list-icon" + (iconTone ? " is-tone-" + iconTone : "") + (iconAdornment ? " wbc-resource-list-icon-adorned" : "")} aria-hidden="true">
        {icon}
        {iconAdornment}
      </span>
      <span className="wbc-artifact-list-copy">
        <b>{label}</b>
        <small title={detailTitle}>{detail}</small>
      </span>
      <span className="wbc-artifact-list-chevron" aria-hidden="true">{WBC_ICONS.chevronRight}</span>
    </button>
  );
}

export { WbcResourceListRow }
