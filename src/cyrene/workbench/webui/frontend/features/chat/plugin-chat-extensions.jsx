// Lean chat-surface plugin hooks keeping composer.jsx, messages.jsx,
// message-actions.jsx, chat-menu-actions.jsx and side-chat-selection.jsx flat.

import { matchPluginMention, pluginMentionChoices } from "./plugin-mentions.mjs"
import { isEntryFailed, resolveToolInvocation } from "./trace-presentation.mjs"
import { composerTarget, formatComposerChip, registerComposerBridge } from "../../platform/composer-bridge.mjs"
import { PluginFrontendService, PluginView, pluginLocalizedField } from "../../platform/plugins.jsx"
import { WorkbenchIcon } from "../../shared/icons/icon-registry.jsx"
import { workbenchServices } from "../../shared/runtime/services.jsx"

var { useEffect: useExtEffect, useState: useExtState } = React;

function usePluginRegistryTick() {
  return React.useSyncExternalStore(PluginFrontendService.subscribe, PluginFrontendService.snapshot, PluginFrontendService.snapshot);
}

function safeContrib() {
  try { return workbenchServices.pluginContributions(); }
  catch (error) { return null; }
}

function hasNamedSlot(name) {
  try {
    var slots = workbenchServices.pluginSlots();
    if (slots && typeof slots.hasEntriesForSlot === "function") return Boolean(slots.hasEntriesForSlot(name));
  } catch (error) {}
  return false;
}

function renderNamedSlot(name, context) {
  try {
    var slots = workbenchServices.pluginSlots();
    if (slots && typeof slots.PluginSlot === "function") {
      return React.createElement(slots.PluginSlot, { name: name, context: context });
    }
  } catch (error) {}
  return null;
}

function WbcPluginMenuItems({ location, context, onClose, className }) {
  usePluginRegistryTick();
  var contrib = safeContrib();
  var items = contrib ? contrib.menuItems(location, context) : [];
  if (!items.length) return null;
  return (
    <>
      <div className="wb-item-context-separator wbc-msg-menu-sep" role="separator" />
      {items.map(function (item) {
        var label = pluginLocalizedField(item, "title") || item.title || item.id;
        var cls = (className || "wbc-msg-menu-item") + (item.tone === "danger" || item.tone === "red" ? " is-danger danger" : "");
        return (
          <button
            key={item.id}
            type="button"
            role="menuitem"
            className={cls}
            onMouseDown={function (e) { if (location === "selection_menu") e.preventDefault(); }}
            onClick={function (event) {
              event.stopPropagation();
              if (onClose) onClose();
              contrib.runMenuItem(item, context);
            }}
          >
            <span className="wbc-plugin-menu-icon" aria-hidden="true">
              <WorkbenchIcon name={item.icon_name} asset={item.icon_asset} packId={item.pack_id} size={14} fallback="sparkles" />
            </span>
            <span>{label}</span>
          </button>
        );
      })}
    </>
  );
}

function usePluginMentions(draft, projectId, chatId) {
  var registry = usePluginRegistryTick();
  var items = registry.workbenchComposerItems;
  var [result, setResult] = useExtState(null);
  useExtEffect(function () {
    if (!draft || !items?.length) return;
    var providers = safeContrib()?.composerItems("mention_provider") || [];
    var requests = providers.map(function (item) {
      return { item, match: matchPluginMention(draft, item.trigger_prefix) };
    }).filter(function (request) { return request.match; });
    if (!requests.length) return;
    var active = true;
    var timer = setTimeout(function () {
      Promise.all(requests.map(function ({ item, match }) {
        return pluginMentionChoices(item, match, chatId, projectId, PluginFrontendService.call).catch(function () { return []; });
      })).then(function (groups) {
        if (active) setResult({ draft, projectId, chatId, items, choices: groups.flat().slice(0, 20) });
      });
    }, 150);
    return function () { active = false; clearTimeout(timer); };
  }, [draft, projectId, chatId, items]);
  return result && result.draft === draft && result.projectId === projectId && result.chatId === chatId && result.items === items
    ? result.choices : [];
}

function applyComposerDraftCommand(detail, handle) {
  if (!detail || typeof detail !== "object") return;
  var payload = detail.payload && typeof detail.payload === "object" ? detail.payload : {};
  if (detail.kind === "insert_text" && typeof payload.text === "string" && payload.text) {
    handle.insertText(payload.text);
  } else if (detail.kind === "set_draft" && typeof payload.text === "string") {
    handle.setDraft(payload.text);
  } else if (detail.kind === "attach_chip") {
    var token = formatComposerChip(payload);
    if (token) handle.insertText(token);
  } else if (detail.kind === "focus") {
    handle.focus();
  }
}

function WbcPluginComposerAbove({ projectId, chatId }) {
  usePluginRegistryTick();
  if (!hasNamedSlot("chat.composer.above")) return null;
  return renderNamedSlot("chat.composer.above", { projectId: projectId, chatId: chatId });
}

function WbcPluginComposerItems({ projectId, chatId, draftRef, setDraft, onInsertText, taRef }) {
  usePluginRegistryTick();
  var [toggles, setToggles] = useExtState({});
  var contrib = safeContrib();
  var items = contrib ? contrib.composerItems() : [];
  var buttons = items.filter(function (i) { return i.kind === "toggle" || i.kind === "action"; });

  useExtEffect(function () {
    var element = taRef?.current?.closest?.(".wbc-composer");
    var handle = {
      element, projectId, chatId,
      getDraft: function () { return String(draftRef && draftRef.current || ""); },
      setDraft: function (text) {
        if (draftRef) draftRef.current = text;
        if (typeof setDraft === "function") setDraft(text);
      },
      insertText: function (text) {
        if (typeof onInsertText === "function") { onInsertText(text); return; }
        if (draftRef && typeof setDraft === "function") {
          var next = (draftRef.current ? draftRef.current + " " : "") + text;
          draftRef.current = next;
          setDraft(next);
        }
      },
      focus: function () {
        if (taRef && taRef.current && typeof taRef.current.focus === "function") taRef.current.focus();
      },
    };
    var unregister = registerComposerBridge(handle, element);
    function onDraftCommand(event) {
      if (composerTarget(event.detail) === handle) applyComposerDraftCommand(event.detail, handle);
    }
    window.addEventListener("cyrene:composer-draft-command", onDraftCommand);
    return function () {
      unregister();
      window.removeEventListener("cyrene:composer-draft-command", onDraftCommand);
    };
  }, [onInsertText, draftRef, setDraft, taRef, projectId, chatId]);

  function onClickItem(item) {
    if (item.kind === "toggle") {
      var nextVal = !(Object.prototype.hasOwnProperty.call(toggles, item.id) ? toggles[item.id] : item.default_active);
      setToggles(function (cur) { return Object.assign({}, cur, { [item.id]: nextVal }); });
      if (item.method) {
        PluginFrontendService.call(item.pack_id, item.method, { item_id: item.local_id, active: nextVal, chat_id: chatId || "" }, projectId || "").catch(function () {});
      }
      return;
    }
    if (item.view) {
      workbenchServices.navigation().navigate({
        type: "plugin_view", packId: item.pack_id, viewId: item.view,
        title: pluginLocalizedField(item, "title") || item.title, projectId: projectId || "",
      });
    } else if (item.method) {
      PluginFrontendService.call(item.pack_id, item.method, { item_id: item.local_id, chat_id: chatId || "" }, projectId || "").catch(function () {});
    }
  }

  var slotActive = hasNamedSlot("chat.composer.toolbar");
  if (!buttons.length && !slotActive) return null;

  return (
    <>
      {buttons.map(function (item) {
        var active = item.kind === "toggle" && Boolean(Object.prototype.hasOwnProperty.call(toggles, item.id) ? toggles[item.id] : item.default_active);
        var label = pluginLocalizedField(item, "title") || item.title;
        return (
          <button
            key={item.id}
            type="button"
            className={"wbc-plugin-composer-btn" + (active ? " is-active" : "")}
            aria-pressed={item.kind === "toggle" ? active : undefined}
            title={pluginLocalizedField(item, "description") || label}
            onClick={function () { onClickItem(item); }}
          >
            <WorkbenchIcon name={item.icon_name} asset={item.icon_asset} text={item.icon_text} packId={item.pack_id} size={14} fallback="sparkles" />
            <span>{label}</span>
          </button>
        );
      })}
      {slotActive ? renderNamedSlot("chat.composer.toolbar", { projectId: projectId, chatId: chatId }) : null}
    </>
  );
}

function WbcPluginMessageDecorators({ msg, position, projectId, chatId }) {
  usePluginRegistryTick();
  var contrib = safeContrib();
  var role = String(msg && msg.role || "assistant");
  var decs = contrib ? contrib.messageDecoratorsFor(role, position) : [];
  var meta = msg && msg.meta && typeof msg.meta === "object" ? msg.meta : {};
  var visible = decs.filter(function (d) { return !d.meta_key || meta[d.meta_key] != null; });
  var slotName = position === "header" ? "chat.message.before" : "chat.message.footer";
  var hasSlot = hasNamedSlot(slotName);
  if (!visible.length && !hasSlot) return null;
  var slotNode = hasSlot ? renderNamedSlot(slotName, { message: msg, projectId: projectId, chatId: chatId }) : null;
  return (
    <div className={"wbc-plugin-msg-decorators is-" + position}>
      {visible.map(function (dec) {
        var label = pluginLocalizedField(dec, "badge_label") || dec.badge_label || (dec.meta_key ? String(meta[dec.meta_key]) : dec.local_id);
        var actionLabel = pluginLocalizedField(dec, "action_label") || dec.action_label;
        if (dec.slot_id) return <React.Fragment key={dec.id}>{renderNamedSlot(dec.slot_id, { message: msg, projectId, chatId })}</React.Fragment>;
        return (
          <span key={dec.id} className={"wbc-plugin-msg-badge tone-" + (dec.tone || "neutral")}>
            <span>{label}</span>
            {dec.action_method && actionLabel ? (
              <button
                type="button"
                className="wbc-plugin-msg-badge-btn"
                onClick={function () {
                  PluginFrontendService.call(dec.pack_id, dec.action_method, { message_id: msg.id, chat_id: chatId || "", meta: meta }, projectId || "").catch(function () {});
                }}
              >
                {actionLabel}
              </button>
            ) : null}
          </span>
        );
      })}
      {slotNode}
    </div>
  );
}

function usePluginToolResults(items) {
  var registry = usePluginRegistryTick();
  if (!registry.toolResultRenderers?.length) return [];
  var contrib = safeContrib();
  if (!contrib) return [];
  return items.map(function ({ kind, entry }) {
    if (kind !== "trace" || !entry || entry.kind === "permission" || isEntryFailed(entry)) return null;
    if (entry.status && entry.status !== "completed") return null;
    var result = entry.output ?? entry.result ?? entry.preview;
    if (result == null) return null;
    var toolName = resolveToolInvocation(entry).effectiveTool;
    var renderer = contrib.toolResultRendererFor(toolName);
    if (!renderer) return null;
    if (renderer.slot_id ? !hasNamedSlot(renderer.slot_id) :
        !registry.frontendViews?.some(function (v) { return v.pack_id === renderer.pack_id && v.id === renderer.view; })) return null;
    return { renderer, toolName, result };
  });
}

function WbcPluginToolResultView({ renderer, toolName, result, projectId, instanceId }) {
  if (renderer.slot_id) {
    return <div className="wbc-plugin-tool-renderer">{renderNamedSlot(renderer.slot_id, { toolName: toolName, result: result, projectId: projectId })}</div>;
  }
  if (!renderer.view) return null;
  return (
    <div className="wbc-plugin-tool-renderer">
      <PluginView
        payload={{
          packId: renderer.pack_id,
          viewId: renderer.view,
          instanceId: String(instanceId || ("tool:" + toolName)),
          title: pluginLocalizedField(renderer, "title") || renderer.title || toolName,
          state: { toolName: toolName, result: result },
        }}
        projectId={projectId || ""}
      />
    </div>
  );
}

export {
  usePluginMentions,
  usePluginToolResults,
  WbcPluginComposerAbove,
  WbcPluginComposerItems,
  WbcPluginMenuItems,
  WbcPluginMessageDecorators,
  WbcPluginToolResultView,
}
