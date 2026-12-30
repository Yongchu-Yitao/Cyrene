// Elevated capability trust management UI inside Plugin Center pack cards.

import { Toggle } from "./shared.jsx"

var CAPABILITY_LABEL_KEYS = {
  ui_slots: ["plugins.trust.ui_slots", "UI Slots (ESM)"],
  theme_stylesheet: ["plugins.trust.theme_stylesheet", "Theme Stylesheet (CSS)"],
  notification_interceptor: ["plugins.trust.notification_interceptor", "Notification Interceptor"],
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
        <strong>{t("plugins.trust.title", "Elevated capabilities")}</strong>
        <small>{t("plugins.trust.hint", "Explicitly grant elevated permissions before this plugin can load custom stylesheets, UI slots, or notification interceptors.")}</small>
      </div>
      <div className="wb-plugin-trust-list">
        {declared.map(function (cap) {
          var meta = CAPABILITY_LABEL_KEYS[cap] || ["", cap];
          var label = meta[0] ? t(meta[0], meta[1]) : cap;
          var granted = isBuiltin || trusted.has(cap);
          return (
            <div key={cap} className="wb-registry-member wb-plugin-trust-row">
              <div className="wb-registry-member-copy">
                <strong>{label}</strong>
                <small>{granted ? t("plugins.trust.granted", "Trusted") : t("plugins.trust.untrusted", "Untrusted")}</small>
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
