// Elevated capability trust management UI inside Plugin Center pack cards.

import { Toggle } from "./shared.jsx"

var CAPABILITY_LABEL_KEYS = {
  ui_slots: [
    "plugins.trust.ui_slots",
    "Custom UI Components",
    "plugins.trust.ui_slots.desc",
    "Show floating widgets, toolbar controls, or input-bar extensions inside the app",
  ],
  theme_stylesheet: [
    "plugins.trust.theme_stylesheet",
    "Custom Appearance Styles",
    "plugins.trust.theme_stylesheet.desc",
    "Apply advanced visual styling to customize how the app looks",
  ],
  notification_interceptor: [
    "plugins.trust.notification_interceptor",
    "Manage App Notifications",
    "plugins.trust.notification_interceptor.desc",
    "Delay, edit, or hide non-critical in-app reminders",
  ],
};

function createPackTrustUpdater(model, tell) {
  return function updatePackTrust(pack, capabilities) {
    if (!pack || model.busy) return;
    var packId = String(pack.id || "");
    if (!packId) return;
    model.setBusy("trust:" + packId);
    model.setNotice("");
    model.pluginService.setPackTrust(packId, capabilities).then(function () {
      tell(model.t("settings.saved", "Saved"), "success");
    }).catch(function (error) {
      tell(error && error.message || String(error), "error");
    }).finally(function () { model.setBusy(""); });
  };
}

function PackElevatedTrustSection({ isPack, pack, disabled, onUpdateTrust, t }) {
  if (isPack === false) return null;
  var declared = Array.isArray(pack && pack.elevated_capabilities) ? pack.elevated_capabilities : [];
  if (!declared.length) return null;
  var trusted = new Set(Array.isArray(pack && pack.trusted_capabilities) ? pack.trusted_capabilities : []);
  var isBuiltin = pack && pack.source === "builtin";

  function toggleCap(cap) {
    if (disabled || isBuiltin || typeof onUpdateTrust !== "function") return;
    var next = new Set(trusted);
    if (next.has(cap)) next.delete(cap);
    else next.add(cap);
    onUpdateTrust(pack, Array.from(next));
  }

  return (
    <div className="wb-plugin-trust-section">
      <div className="wb-plugin-trust-head">
        <strong>{t("plugins.trust.title", "Advanced permissions")}</strong>
        <small>{t("plugins.trust.hint", "Turn on only for plugins you trust. These permissions let a plugin customize the app interface or manage in-app reminders.")}</small>
      </div>
      <div className="wb-plugin-trust-list">
        {declared.map(function (cap) {
          var meta = CAPABILITY_LABEL_KEYS[cap] || ["", cap, "", ""];
          var label = meta[0] ? t(meta[0], meta[1]) : cap;
          var desc = meta[2] ? t(meta[2], meta[3]) : "";
          var granted = isBuiltin || trusted.has(cap);
          var status = granted ? t("plugins.trust.granted", "Allowed") : t("plugins.trust.untrusted", "Not allowed");
          return (
            <div key={cap} className="wb-registry-member wb-plugin-trust-row">
              <div className="wb-registry-member-copy">
                <strong>{label}</strong>
                <small>{desc ? (desc + " · " + status) : status}</small>
              </div>
              {Toggle(granted, function () { toggleCap(cap); }, disabled || isBuiltin, label)}
            </div>
          );
        })}
      </div>
    </div>
  );
}

export { PackElevatedTrustSection, createPackTrustUpdater }
