import test from "node:test";
import assert from "node:assert/strict";
import { harness } from "./hook-harness.test.mjs";

function mountBridge(file, extras = {}) {
  const listeners = new Map();
  const events = [];
  const win = {
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      listeners.get(type)?.delete(fn);
    },
    dispatchEvent(event) {
      events.push(event);
      for (const fn of [...(listeners.get(event.type) || [])]) fn(event);
      return !event.defaultPrevented;
    },
  };
  class FakeCustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.detail = init.detail;
      this.cancelable = Boolean(init.cancelable);
      this.defaultPrevented = false;
    }
    preventDefault() { this.defaultPrevented = true; }
  }
  let activeHooks = null;
  const React = {
    createElement: () => null,
    useEffect: (...args) => activeHooks.useWbcEffect(...args),
    useRef: (...args) => activeHooks.useWbcRef(...args),
  };
  const h = harness(file, {
    React,
    pluginLocalizedField: (item, field) => String(item && item[field] || ""),
    ...extras,
  });
  h.context.window = win;
  h.context.CustomEvent = FakeCustomEvent;
  return {
    h, win, events, CustomEvent: FakeCustomEvent,
    setHooks(hooks) { activeHooks = hooks; },
  };
}

test("assistant bridge handles cyrene plugin splits without work bridge stealing them, and vice versa", () => {
  const shared = mountBridge("./rail-topbar-bridge.jsx");
  const assistantOpened = [];
  const workOpened = [];
  const tool = { pack_id: "provider_usage", id: "usage", view: "usage", title: "Provider 用量", subtitle: "实时" };

  let assistantOpts = {
    enabled: true,
    active: true,
    loading: false,
    activeChatId: "assistant_global",
    protectedChatId: "assistant_global",
    projectId: "__personal_assistant__",
    paneLayout: { left: [{ id: "chat:assistant_global", kind: "chat", payload: "assistant_global" }], right: [] },
    paneLayoutsByChat: {},
    onOpenPluginView: (payload, options) => assistantOpened.push({ payload, options }),
    onUpdatePaneCard: () => {},
  };
  const workOpts = {
    fileEntryAvailable: true,
    fileToolsExpanded: false,
    collapsed: false,
    railMode: "chat",
    projectId: "proj-1",
    terminals: [],
    onOpenPluginTool: (item, options) => workOpened.push({ item, options }),
  };

  shared.h.run((mod, hooks) => {
    shared.setHooks(hooks);
    mod.WbcTopbarRailBridge(workOpts);
    mod.WbcAssistantRuntimeDockBridge(assistantOpts);
    return null;
  });

  const cyreneEvt = new shared.CustomEvent("workbench:runtime-dock-action", {
    detail: {
      type: "open-plugin",
      targetPage: "cyrene",
      tool,
      openOptions: { replaceWorkspace: false, restore: false, side: "right", ownerScope: "chat" },
    },
    cancelable: true,
  });
  shared.win.dispatchEvent(cyreneEvt);
  assert.equal(cyreneEvt.defaultPrevented, true);
  assert.equal(workOpened.length, 0);
  assert.equal(assistantOpened.length, 1);
  assert.equal(assistantOpened[0].payload.packId, "provider_usage");
  assert.equal(assistantOpened[0].payload.viewId, "usage");
  assert.equal(assistantOpened[0].payload.projectId, "__personal_assistant__");
  assert.deepEqual({ ...assistantOpened[0].options }, {
    side: "right",
    replaceWorkspace: false,
    restore: false,
    ownerScope: "chat",
  });

  const chatEvt = new shared.CustomEvent("workbench:runtime-dock-action", {
    detail: {
      type: "open-plugin",
      targetPage: "chat",
      tool,
      openOptions: { replaceWorkspace: false, restore: false, side: "right", ownerScope: "chat" },
    },
    cancelable: true,
  });
  shared.win.dispatchEvent(chatEvt);
  assert.equal(chatEvt.defaultPrevented, true);
  assert.equal(assistantOpened.length, 1);
  assert.equal(workOpened.length, 1);
  shared.h.unmount();
});

test("pending assistant plugin action waits for readiness and is not consumed by work bridge", () => {
  const shared = mountBridge("./rail-topbar-bridge.jsx");
  const assistantOpened = [];
  const workOpened = [];
  const tool = { pack_id: "provider_usage", id: "usage", view: "usage", title: "Provider 用量" };
  shared.win.__cyrenePendingRuntimeAction = {
    type: "open-plugin",
    targetPage: "cyrene",
    tool,
    openOptions: { replaceWorkspace: false, restore: false, side: "right", ownerScope: "chat" },
  };

  let loading = true;
  let activeChatId = "";
  shared.h.run((mod, hooks) => {
    shared.setHooks(hooks);
    mod.WbcTopbarRailBridge({
      fileEntryAvailable: false,
      fileToolsExpanded: false,
      collapsed: false,
      railMode: "chat",
      projectId: "proj-1",
      terminals: [],
      onOpenPluginTool: (item) => workOpened.push(item),
    });
    mod.WbcAssistantRuntimeDockBridge({
      enabled: true,
      active: true,
      loading,
      activeChatId,
      protectedChatId: "assistant_global",
      projectId: "__personal_assistant__",
      paneLayout: { left: [], right: [] },
      paneLayoutsByChat: {},
      onOpenPluginView: (payload, options) => assistantOpened.push({ payload, options }),
      onUpdatePaneCard: () => {},
    });
    return null;
  });

  assert.equal(workOpened.length, 0);
  assert.equal(assistantOpened.length, 0);
  assert.ok(shared.win.__cyrenePendingRuntimeAction, "pending cyrene action stays queued while assistant loads");

  loading = false;
  activeChatId = "assistant_global";
  shared.h.flush();
  assert.equal(shared.win.__cyrenePendingRuntimeAction, null);
  assert.equal(assistantOpened.length, 1);
  assert.equal(assistantOpened[0].payload.packId, "provider_usage");
  shared.h.unmount();
});

test("assistant plugin open avoids overwriting a right-docked protected chat, reuses open plugins, and syncs active state", () => {
  const shared = mountBridge("./rail-topbar-bridge.jsx");
  const opened = [];
  const updated = [];
  const tool = { pack_id: "provider_usage", id: "usage", view: "usage", title: "Provider 用量" };
  let paneLayout = {
    left: [{ id: "file:notes.md", kind: "file", payload: { path: "notes.md" } }],
    right: [{ id: "chat:assistant_global", kind: "chat", payload: "assistant_global" }],
  };

  shared.h.run((mod, hooks) => {
    shared.setHooks(hooks);
    mod.WbcAssistantRuntimeDockBridge({
      enabled: true,
      active: true,
      loading: false,
      activeChatId: "assistant_global",
      protectedChatId: "assistant_global",
      projectId: "__personal_assistant__",
      paneLayout,
      paneLayoutsByChat: { assistant_global: paneLayout },
      onOpenPluginView: (payload, options) => opened.push({ payload, options }),
      onUpdatePaneCard: (cardId, updater) => updated.push({ cardId, card: updater({ id: cardId, kind: "plugin-view", payload: { packId: "provider_usage", viewId: "usage" } }) }),
    });
    return null;
  });

  // Protected chat is on the right, so the plugin splits on the left instead of clobbering it.
  shared.win.dispatchEvent(new shared.CustomEvent("workbench:runtime-dock-action", {
    detail: { type: "open-plugin", targetPage: "cyrene", tool },
    cancelable: true,
  }));
  assert.equal(opened.length, 1);
  assert.equal(opened[0].options.side, "left");

  // Once open in the assistant layout, active plugin sync advertises it to the topbar runtime dock.
  paneLayout = {
    left: [{ id: "plugin-view:provider_usage:usage:default", kind: "plugin-view", payload: { packId: "provider_usage", viewId: "usage", instanceId: "default" } }],
    right: [{ id: "chat:assistant_global", kind: "chat", payload: "assistant_global" }],
  };
  shared.h.flush();
  assert.equal(shared.win.__cyreneAssistantPluginViews.length, 1);
  assert.equal(shared.win.__cyreneAssistantPluginViews[0].payload.packId, "provider_usage");

  // Clicking the same plugin again without new state reuses the open pane without duplicating it.
  shared.win.dispatchEvent(new shared.CustomEvent("workbench:runtime-dock-action", {
    detail: { type: "open-plugin", targetPage: "cyrene", tool },
    cancelable: true,
  }));
  assert.equal(opened.length, 1);
  assert.equal(updated.length, 0);

  // Clicking with fresh state updates the open pane in place.
  shared.win.dispatchEvent(new shared.CustomEvent("workbench:runtime-dock-action", {
    detail: { type: "open-plugin", targetPage: "cyrene", tool: { ...tool, state: { range: "24h" } } },
    cancelable: true,
  }));
  assert.equal(opened.length, 1);
  assert.equal(updated.length, 1);
  assert.deepEqual({ ...updated[0].card.payload.state }, { range: "24h" });

  // Closing the plugin clears the synced active state.
  paneLayout = { left: [], right: [{ id: "chat:assistant_global", kind: "chat", payload: "assistant_global" }] };
  shared.h.flush();
  assert.deepEqual([...shared.win.__cyreneAssistantPluginViews], []);
  shared.h.unmount();
});
