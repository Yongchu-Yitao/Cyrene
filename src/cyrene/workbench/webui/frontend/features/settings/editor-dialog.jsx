import { WbModalHeader } from "../../shared/feedback/modal-parts.jsx"
import { workbenchServices } from "../../shared/runtime/services.jsx"

var EDITOR_ICON = <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round"><path d="M4 7h10M18 7h2M4 17h4M12 17h8" /><circle cx="16" cy="7" r="2" /><circle cx="10" cy="17" r="2" /></svg>

export function EditorDialog({ title, subtitle, tone = "blue", icon, onClose, busy = false, className = "", children }) {
  const t = workbenchServices.i18n().t
  const dialog = React.useRef(null)
  const titleId = React.useId()
  React.useLayoutEffect(() => {
    const node = dialog.current
    node.showModal()
    return () => node.close()
  }, [])
  return <dialog className={"svc-editor-dialog " + className} ref={dialog} aria-labelledby={titleId}
    onCancel={event => { event.preventDefault(); if (!busy) onClose() }}>
    <WbModalHeader as="header" titleTag="h3" titleId={titleId} title={title} subtitle={subtitle} tone={tone} icon={icon || EDITOR_ICON} closeLabel={t("settings.closeEditor")} closeDisabled={busy} onClose={onClose} />
    <div className="wb-modal-body svc-editor-body">{children}</div>
  </dialog>
}
