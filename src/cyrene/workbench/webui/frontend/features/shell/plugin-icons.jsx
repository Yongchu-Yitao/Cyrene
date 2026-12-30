// Compatibility adapter delegating plugin icon lookups to the unified
// shared icon registry.

import {
  WORKBENCH_ICON_NAMES,
  WorkbenchIcon,
  resolvePackAssetUrl,
} from "../../shared/icons/icon-registry.jsx"

var PLUGIN_ICON_NAMES = WORKBENCH_ICON_NAMES;

function pickPair(primary, secondary, snake, camel) {
  var a = primary && (primary[snake] || primary[camel]);
  var b = secondary && (secondary[snake] || secondary[camel]);
  return String(a || b || "").trim();
}

function resolvePluginIconAssetUrl(decl, state) {
  var rawAsset = pickPair(state, decl, "icon_asset", "iconAsset");
  var packId = pickPair(decl, state, "pack_id", "packId");
  return resolvePackAssetUrl(packId, rawAsset);
}

function pluginIslandGlyph(decl, state) {
  var packId = pickPair(decl, state, "pack_id", "packId");
  var asset = pickPair(state, decl, "icon_asset", "iconAsset");
  var name = pickPair(state, decl, "icon_name", "iconName");
  var text = pickPair(state, decl, "icon_text", "iconText") || String(decl && decl.icon || "").trim();
  return <WorkbenchIcon name={name} asset={asset} text={text} packId={packId} size={14} fallback="sparkles" />;
}

export {
  PLUGIN_ICON_NAMES,
  resolvePluginIconAssetUrl,
  pluginIslandGlyph,
}
