import { ActionIcon } from "./action-icon.jsx"

export function SettingsBreadcrumb({ parent, current, onBack, direction }) {
  return <div className="settings-crumb" data-slide-direction={direction}>
    {onBack
      ? <button key={"back:" + parent} type="button" className="settings-crumb-part" onClick={onBack}>{parent}</button>
      : <span key={"group:" + parent} className="settings-crumb-part">{parent}</span>}
    <ActionIcon name="chevron-right"/>
    <h1 key={current} className="settings-crumb-part" aria-current="page">{current}</h1>
  </div>;
}
