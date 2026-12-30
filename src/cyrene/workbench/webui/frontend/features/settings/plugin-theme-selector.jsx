// Plugin-contributed WORKBENCH_THEME selector cards for Settings -> Appearance.

import { FieldRow } from "./shared.jsx"
import { pluginLocalizedField } from "../../platform/plugins.jsx"
import { workbenchServices } from "../../shared/runtime/services.jsx"

var { useEffect: useThemeEffect, useState: useThemeState } = React;

function themePreviewColors(theme, actualTheme) {
  if (Array.isArray(theme && theme.preview_swatches) && theme.preview_swatches.length) {
    return theme.preview_swatches.slice(0, 4);
  }
  var mode = actualTheme === "light" ? "light" : "dark";
  var tokens = (theme && theme.tokens && (theme.tokens[mode] || theme.tokens.dark || theme.tokens.light)) || {};
  return [tokens["--bg"], tokens["--bg-2"], tokens["--accent"], tokens["--text"]].filter(Boolean).slice(0, 4);
}

function PluginThemeSelector({ t, actualTheme }) {
  var [snap, setSnap] = useThemeState(function () {
    try { return workbenchServices.theme().getSnapshot(); }
    catch (error) { return { pluginThemeId: "", themes: [] }; }
  });

  useThemeEffect(function () {
    try { return workbenchServices.theme().subscribe(setSnap); }
    catch (error) { return undefined; }
  }, []);

  var themes = Array.isArray(snap && snap.themes) ? snap.themes : [];
  if (!themes.length) return null;
  var selectedId = String(snap && snap.pluginThemeId || "");

  function pickTheme(id) {
    try { workbenchServices.theme().setPluginThemeId(id); }
    catch (error) {}
  }

  return FieldRow(
    t("settings.pluginThemes", "Theme packs"),
    t("settings.pluginThemesHint", "Apply color palettes, fonts, and visual presets contributed by enabled plugins."),
    <div className="wb-plugin-theme-grid" role="radiogroup" aria-label={t("settings.pluginThemes", "Theme packs")}>
      <button
        type="button"
        role="radio"
        aria-checked={!selectedId}
        className={"wb-plugin-theme-card" + (!selectedId ? " active" : "")}
        onClick={function () { pickTheme(""); }}
      >
        <span className="wb-plugin-theme-swatches" aria-hidden="true">
          <i style={{ background: actualTheme === "light" ? "#f5f6f8" : "#151922" }} />
          <i style={{ background: actualTheme === "light" ? "#ffffff" : "#1f2633" }} />
          <i style={{ background: "#4d9a78" }} />
        </span>
        <span className="wb-plugin-theme-meta">
          <b>{t("settings.pluginThemeDefault", "Cyrene Default")}</b>
          <small>{t("settings.pluginThemeDefaultHint", "Built-in palette")}</small>
        </span>
      </button>
      {themes.map(function (item) {
        var active = selectedId === item.id;
        var title = pluginLocalizedField(item, "title") || item.title || item.id;
        var desc = pluginLocalizedField(item, "description") || item.description || item.pack_id;
        var swatches = themePreviewColors(item, actualTheme);
        return (
          <button
            key={item.id}
            type="button"
            role="radio"
            aria-checked={active}
            className={"wb-plugin-theme-card" + (active ? " active" : "")}
            onClick={function () { pickTheme(item.id); }}
          >
            <span className="wb-plugin-theme-swatches" aria-hidden="true">
              {swatches.map(function (color, idx) { return <i key={idx} style={{ background: color }} />; })}
            </span>
            <span className="wb-plugin-theme-meta">
              <b>{title}</b>
              <small>{desc}</small>
            </span>
          </button>
        );
      })}
    </div>,
    undefined,
    "setting-plugin-themes",
  );
}

export { PluginThemeSelector }
