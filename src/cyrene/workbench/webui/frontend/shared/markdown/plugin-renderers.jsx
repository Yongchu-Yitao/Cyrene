// Mounts plugin-contributed MARKDOWN_RENDERER views/slots on matching fenced code blocks.

import { PluginView, pluginLocalizedField } from "../../platform/plugins.jsx"
import { workbenchServices } from "../runtime/services.jsx"

var mountedRoots = typeof WeakMap === "function" ? new WeakMap() : null;

function renderMarkdownSlot(slotId, payload) {
  try {
    var slots = workbenchServices.pluginSlots();
    if (slots && typeof slots.PluginSlot === "function") {
      return React.createElement(slots.PluginSlot, { name: slotId, context: payload });
    }
  } catch (error) {}
  return null;
}

function findFenceRenderer(lang) {
  try {
    var contrib = workbenchServices.pluginContributions();
    if (contrib && typeof contrib.markdownRendererForFence === "function") {
      return contrib.markdownRendererForFence(lang);
    }
  } catch (error) {}
  return null;
}

function buildMarkdownNode(renderer, lang, code) {
  if (renderer.slot_id) {
    return renderMarkdownSlot(renderer.slot_id, { language: lang, code: code, renderer: renderer });
  }
  if (!renderer.view) return null;
  var title = pluginLocalizedField(renderer, "title") || renderer.title || lang;
  return React.createElement(PluginView, {
    payload: {
      packId: renderer.pack_id,
      viewId: renderer.view,
      instanceId: "md:" + renderer.id + ":" + String(code || "").length,
      title: title,
      state: { language: lang, code: code },
    },
  });
}

function renderIntoHost(host, node) {
  if (typeof ReactDOM.createRoot === "function") {
    var root = ReactDOM.createRoot(host);
    root.render(node);
    if (mountedRoots) mountedRoots.set(host, root);
  } else if (typeof ReactDOM.render === "function") {
    ReactDOM.render(node, host);
  }
}

function mountPluginMarkdownBlock(pre, lang, code) {
  if (!pre || !lang || pre.dataset.pluginMdMounted === "1" || typeof ReactDOM === "undefined") return false;
  var renderer = findFenceRenderer(lang);
  if (!renderer) return false;
  var node = buildMarkdownNode(renderer, lang, code);
  if (!node) return false;
  pre.dataset.pluginMdMounted = "1";
  var host = document.createElement("div");
  host.className = "wbc-plugin-md-block";
  host.dataset.pluginMdRenderer = String(renderer.id || "");
  pre.insertAdjacentElement("afterend", host);
  renderIntoHost(host, node);
  return true;
}

export { mountPluginMarkdownBlock }
