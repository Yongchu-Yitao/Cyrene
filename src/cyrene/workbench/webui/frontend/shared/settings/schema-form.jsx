// Declarative schema-driven Settings form for WORKBENCH_SETTINGS_PAGE packs.
// Reads specs from /api/settings/describe and values from /api/settings/namespaces/{ns},
// saving atomically through the revisioned settings service.

import { FieldRow, Toggle, readSettingsResponse, settingsFetch, showSettingsToast } from "../../features/settings/shared.jsx"
import { pluginLocalizedField } from "../../platform/plugins.jsx"

var { useEffect: useFormEffect, useState: useFormState } = React;

function resolveFieldLabel(field, spec, t) {
  var localized = pluginLocalizedField(field, "label") || pluginLocalizedField(spec && spec.ui, "label");
  return localized || (field && field.label) || (spec && spec.ui && spec.ui.label) || (spec && spec.key) || t("settings.title");
}

function resolveFieldHint(field, spec) {
  return pluginLocalizedField(field, "description")
    || pluginLocalizedField(spec && spec.ui, "description")
    || (field && field.description)
    || (spec && spec.ui && spec.ui.description)
    || "";
}

function resolveWidget(spec, field) {
  return String((field && field.widget) || (spec.ui && spec.ui.widget) || "");
}

function renderNumberControl(spec, field, value, busy, onChange, widget) {
  var step = spec.value_type === "integer" ? 1 : ((field && field.step) || 0.1);
  return (
    <input
      className="wb-input"
      type={widget === "slider" ? "range" : "number"}
      min={spec.minimum != null ? spec.minimum : undefined}
      max={spec.maximum != null ? spec.maximum : undefined}
      step={step}
      value={value == null ? "" : String(value)}
      disabled={busy}
      onChange={function (e) {
        var num = spec.value_type === "integer" ? parseInt(e.target.value, 10) : parseFloat(e.target.value);
        if (Number.isFinite(num)) onChange(num);
      }}
    />
  );
}

function renderJsonControl(value, busy, onChange, t) {
  var textVal = typeof value === "string" ? value : JSON.stringify(value == null ? {} : value, null, 2);
  return (
    <textarea
      className="wb-input wb-schema-json-input"
      rows={4}
      defaultValue={textVal}
      disabled={busy}
      onBlur={function (e) {
        try { onChange(JSON.parse(e.target.value)); }
        catch (err) { showSettingsToast(t("settings.schemaInvalidJson", "Invalid JSON format"), "error"); }
      }}
    />
  );
}

function resolveTextPlaceholder(spec, field, value, t) {
  if (spec.secret && value && value.configured) {
    return t("settings.schemaSecretConfigured", "Configured (enter new value to replace)");
  }
  return String((field && field.placeholder) || (spec.ui && spec.ui.placeholder) || "");
}

function renderTextControl(spec, field, value, busy, onChange, t, widget) {
  var isSecret = Boolean(spec.secret);
  var inputType = isSecret || widget === "password" ? "password" : "text";
  var displayValue = isSecret && value && typeof value === "object" ? "" : String(value == null ? "" : value);
  var placeholder = resolveTextPlaceholder(spec, field, value, t);
  return (
    <input
      className="wb-input"
      type={inputType}
      defaultValue={displayValue}
      placeholder={placeholder}
      disabled={busy}
      onBlur={function (e) {
        var next = e.target.value;
        if (isSecret && !next) return;
        if (next !== displayValue) onChange(next);
      }}
    />
  );
}

function renderControlForSpec(spec, field, value, busy, onChange, t) {
  var widget = resolveWidget(spec, field);
  if (spec.value_type === "boolean") {
    return Toggle(Boolean(value), function () { onChange(!value); }, busy, spec.key);
  }
  if (Array.isArray(spec.enum) && spec.enum.length) {
    return (
      <select className="wb-select" value={String(value == null ? "" : value)} disabled={busy} onChange={function (e) { onChange(e.target.value); }}>
        {spec.enum.map(function (opt) { return <option key={String(opt)} value={String(opt)}>{String(opt)}</option>; })}
      </select>
    );
  }
  if (spec.value_type === "number" || spec.value_type === "integer") {
    return renderNumberControl(spec, field, value, busy, onChange, widget);
  }
  if (spec.value_type === "color" || widget === "color") {
    var safeColor = /^#[0-9a-f]{6}$/i.test(String(value || "")) ? String(value) : "#63b38f";
    return <input className="wb-input wb-schema-color-input" type="color" value={safeColor} disabled={busy} onChange={function (e) { onChange(e.target.value); }} />;
  }
  if (spec.value_type === "json" || widget === "json") {
    return renderJsonControl(value, busy, onChange, t);
  }
  return renderTextControl(spec, field, value, busy, onChange, t, widget);
}

function PluginSettingsSchemaForm({ page, t }) {
  var [specs, setSpecs] = useFormState([]);
  var [valuesByNs, setValuesByNs] = useFormState({});
  var [revisionsByNs, setRevisionsByNs] = useFormState({});
  var [loading, setLoading] = useFormState(true);
  var [busyKey, setBusyKey] = useFormState("");
  var pageId = String(page && page.id || "");

  useFormEffect(function () {
    var cancelled = false;
    setLoading(true);
    settingsFetch("/api/settings/describe").then(readSettingsResponse).then(function (desc) {
      if (cancelled) return null;
      var matched = (Array.isArray(desc.settings) ? desc.settings : []).filter(function (item) {
        return item && item.tab === pageId;
      });
      setSpecs(matched);
      var namespaces = Array.from(new Set(matched.map(function (item) { return item.namespace; }).filter(Boolean)));
      return Promise.all(namespaces.map(function (ns) {
        return settingsFetch("/api/settings/namespaces/" + encodeURIComponent(ns))
          .then(readSettingsResponse)
          .then(function (payload) { return { ns: ns, payload: payload }; })
          .catch(function () { return { ns: ns, payload: { values: {}, revision: 0 } }; });
      }));
    }).then(function (results) {
      if (cancelled || !results) return;
      var nextValues = {};
      var nextRevs = {};
      results.forEach(function (entry) {
        nextValues[entry.ns] = entry.payload.values || {};
        nextRevs[entry.ns] = entry.payload.revision;
      });
      setValuesByNs(nextValues);
      setRevisionsByNs(nextRevs);
    }).catch(function () {}).finally(function () {
      if (!cancelled) setLoading(false);
    });
    return function () { cancelled = true; };
  }, [pageId]);

  function saveField(spec, nextValue) {
    var ns = spec.namespace || "runtime";
    setBusyKey(spec.key);
    var body = { changes: {}, expected_revision: revisionsByNs[ns] };
    body.changes[spec.key] = nextValue;
    settingsFetch("/api/settings/namespaces/" + encodeURIComponent(ns), {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }).then(readSettingsResponse).then(function (result) {
      setRevisionsByNs(function (cur) { return Object.assign({}, cur, { [ns]: result.revision }); });
      setValuesByNs(function (cur) {
        var nsVals = Object.assign({}, cur[ns] || {}, { [spec.key]: spec.secret ? { configured: true } : nextValue });
        return Object.assign({}, cur, { [ns]: nsVals });
      });
      showSettingsToast(t("settings.saved", "Saved"), "success");
    }).catch(function (err) {
      showSettingsToast(String(err && err.message || err), "error");
    }).finally(function () { setBusyKey(""); });
  }

  var fieldMetaByKey = {};
  (Array.isArray(page && page.fields) ? page.fields : []).forEach(function (f) {
    if (f && f.key) fieldMetaByKey[String(f.key)] = f;
  });

  if (loading) {
    return <div className="settings-panel"><div className="wb-schema-loading">{t("common.loading", "Loading…")}</div></div>;
  }
  if (!specs.length) {
    return <div className="settings-panel"><div className="wb-schema-empty">{t("settings.pluginNoSchemaFields", "This plugin has no configurable settings.")}</div></div>;
  }
  return (
    <div className="settings-panel">
      {specs.map(function (spec) {
        var field = fieldMetaByKey[spec.key] || null;
        var nsVals = valuesByNs[spec.namespace] || {};
        var current = Object.prototype.hasOwnProperty.call(nsVals, spec.key) ? nsVals[spec.key] : spec.default;
        var anchorId = "setting-plugin-" + String(spec.key).replace(/[^A-Za-z0-9_-]/g, "-");
        return (
          <React.Fragment key={spec.key}>
            {FieldRow(
              resolveFieldLabel(field, spec, t),
              resolveFieldHint(field, spec),
              renderControlForSpec(spec, field, current, busyKey === spec.key, function (next) { saveField(spec, next); }, t),
              undefined,
              anchorId,
            )}
          </React.Fragment>
        );
      })}
    </div>
  );
}

export { PluginSettingsSchemaForm }
