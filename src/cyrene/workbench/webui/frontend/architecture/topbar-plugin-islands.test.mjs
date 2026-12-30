import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";
import { transformSync } from "esbuild";

import {
  PLUGIN_ISLAND_DOT_WIDTH,
  PLUGIN_ISLAND_FULL_MIN_WIDTH,
  PLUGIN_ISLAND_FULL_MAX_WIDTH,
  PLUGIN_ISLAND_GAP,
  computeRightIslandBudget,
  resolveIslandSlotWidth,
  allocatePluginIslands,
} from "../features/shell/topbar-plugin-island-budget.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(__dirname, "..");

function loadJsxModule(relPath, extraGlobals = {}) {
  const source = fs.readFileSync(path.join(frontendRoot, relPath), "utf8");
  const stripped = source
    .replace(/^import\s+[\s\S]*?from\s+["'][^"']+["'];?\s*$/gm, "")
    .replace(/export\s*\{([\s\S]*?)\};?\s*$/, "module.exports = { $1 };");
  const { code } = transformSync(stripped, { loader: "jsx", format: "cjs" });
  const module = { exports: {} };
  const sandbox = {
    module,
    exports: module.exports,
    React: {
      useState: (init) => [typeof init === "function" ? init() : init, () => {}],
      useEffect: () => {},
      createElement: () => null,
      Fragment: Symbol("Fragment"),
    },
    window: {},
    ...extraGlobals,
  };
  vm.runInNewContext(code, sandbox, { filename: relPath });
  return module.exports;
}

test("computeRightIslandBudget preserves center island and drag guard space", () => {
  const budget = computeRightIslandBudget({
    topbarWidth: 1440,
    centerWidth: 440,
    rightBaseWidth: 180,
    rightExtrasWidth: 48,
    dragGuardPx: 96,
  });
  // sideTrackWidth = (1440 - 440) / 2 = 500; 500 - 180 - 48 - 96 = 176
  assert.equal(budget, 176);

  const narrow = computeRightIslandBudget({
    topbarWidth: 760,
    centerWidth: 440,
    rightBaseWidth: 180,
    rightExtrasWidth: 48,
    dragGuardPx: 96,
  });
  assert.equal(narrow, 0);
});

test("allocatePluginIslands packs by priority, degrades full->dot->menu, and respects width overrides", () => {
  const candidates = [
    {
      key: "pack_a/remote",
      decl: { width: "full", compact_fallback: "dot", priority: 80 },
      state: { updated_at: 200 },
      measuredFullWidth: 120,
    },
    {
      key: "pack_b/build",
      decl: { width: "full", compact_fallback: "dot", priority: 60 },
      state: { updated_at: 300 },
      measuredFullWidth: 110,
    },
    {
      key: "pack_c/timer",
      decl: { width: "full", compact_fallback: "menu", priority: 40 },
      state: { updated_at: 100 },
      measuredFullWidth: 100,
    },
  ];

  // Budget = 180px:
  // 1) pack_a/remote full (120 + 10 = 130) -> docked full, remaining 50px
  // 2) pack_b/build full (110 + 10 = 120) doesn't fit, fallback dot (36 + 10 = 46) fits -> docked dot, remaining 4px
  // 3) pack_c/timer doesn't fit -> overflow to Plugin Menu
  const result = allocatePluginIslands(candidates, 180, {});
  assert.equal(result.docked.length, 2);
  assert.equal(result.docked[0].key, "pack_a/remote");
  assert.equal(result.docked[0].resolvedWidth, "full");
  assert.equal(result.docked[0].slotWidthPx, 120);
  assert.equal(result.docked[1].key, "pack_b/build");
  assert.equal(result.docked[1].resolvedWidth, "dot");
  assert.equal(result.docked[1].slotWidthPx, PLUGIN_ISLAND_DOT_WIDTH);
  assert.equal(result.overflow.length, 1);
  assert.equal(result.overflow[0].key, "pack_c/timer");

  // User override forcing pack_a/remote to "dot" frees room for pack_b/build as "full"
  const overridden = allocatePluginIslands(candidates, 180, { "pack_a/remote": "dot" });
  assert.equal(overridden.docked.length, 2);
  assert.equal(overridden.docked[0].resolvedWidth, "dot");
  assert.equal(overridden.docked[1].resolvedWidth, "full");

  // Zero budget sends every island to Plugin Menu without losing any
  const zero = allocatePluginIslands(candidates, 0, {});
  assert.equal(zero.docked.length, 0);
  assert.equal(zero.overflow.length, 3);
  assert.equal(PLUGIN_ISLAND_GAP, 10);
});

test("topbar visibility store persists hide/show toggles and width overrides", () => {
  const backing = new Map();
  const storage = {
    getItem: (k) => (backing.has(k) ? backing.get(k) : null),
    setItem: (k, v) => { backing.set(k, String(v)); },
  };
  const { createTopbarVisibilityStore, TOPBAR_VISIBILITY_STORAGE_KEY } = loadJsxModule(
    "features/shell/topbar-visibility-store.jsx",
    { localStorage: storage },
  );

  const store = createTopbarVisibilityStore(storage);
  assert.equal(store.snapshot().showTerminal, true);
  assert.equal(store.snapshot().showPlugins, true);

  store.setShowTerminal(false);
  store.setShowPlugins(false);
  store.setIslandHidden("pack_a/remote", true);
  store.setIslandWidth("pack_a/remote", "dot");

  const snap = store.snapshot();
  assert.equal(snap.showTerminal, false);
  assert.equal(snap.showPlugins, false);
  assert.equal(snap.hiddenIslands["pack_a/remote"], true);
  assert.equal(snap.widthOverrides["pack_a/remote"], "dot");
  assert.ok(backing.has(TOPBAR_VISIBILITY_STORAGE_KEY));

  // New store instance restores persisted preferences
  const restored = createTopbarVisibilityStore(storage);
  assert.equal(restored.snapshot().showTerminal, false);
  assert.equal(restored.snapshot().hiddenIslands["pack_a/remote"], true);
  assert.equal(restored.snapshot().widthOverrides["pack_a/remote"], "dot");

  // Reset restores defaults
  restored.reset();
  assert.equal(restored.snapshot().showTerminal, true);
  assert.equal(restored.snapshot().showPlugins, true);
  assert.equal(Object.keys(restored.snapshot().hiddenIslands).length, 0);
});

test("PluginView topbar-island message handler binds host packId and blocks cross-pack spoofing", () => {
  const { handlePluginStateOrIslandMessage } = loadJsxModule(
    "platform/plugin-topbar-islands.jsx",
    { workbenchServices: { api: () => ({ json: () => Promise.resolve({}) }) } },
  );
  const calls = [];
  const fakeService = {
    updateTopbarIslandState: (packId, islandId, patch, projectId) => {
      calls.push({ op: "update", packId, islandId, patch, projectId });
    },
    dismissTopbarIslandState: (packId, islandId) => {
      calls.push({ op: "dismiss", packId, islandId });
    },
  };

  // Even if iframe tries to send packId: "victim_pack", host binds it to "sender_pack"
  const handledUpdate = handlePluginStateOrIslandMessage(
    fakeService,
    { type: "topbar-island:update", packId: "victim_pack", islandId: "badge", state: { label: "Hi" } },
    "sender_pack",
    "proj_1",
  );
  assert.equal(handledUpdate, true);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].op, "update");
  assert.equal(calls[0].packId, "sender_pack");
  assert.equal(calls[0].islandId, "badge");
  assert.equal(calls[0].projectId, "proj_1");

  const handledDismiss = handlePluginStateOrIslandMessage(
    fakeService,
    { type: "topbar-island:dismiss", packId: "victim_pack", islandId: "badge" },
    "sender_pack",
    "proj_1",
  );
  assert.equal(handledDismiss, true);
  assert.equal(calls[1].op, "dismiss");
  assert.equal(calls[1].packId, "sender_pack");
});

test("full mode width adapts down to 36px and up to 148px with fallback default", () => {
  assert.equal(PLUGIN_ISLAND_FULL_MIN_WIDTH, 36);
  assert.equal(PLUGIN_ISLAND_FULL_MAX_WIDTH, 148);
  assert.equal(resolveIslandSlotWidth({ measuredFullWidth: 48 }, "full"), 48);
  assert.equal(resolveIslandSlotWidth({ measuredFullWidth: 20 }, "full"), 36);
  assert.equal(resolveIslandSlotWidth({ measuredFullWidth: 220 }, "full"), 148);
  assert.equal(resolveIslandSlotWidth({ measuredFullWidth: 0 }, "full"), 104);
  assert.equal(resolveIslandSlotWidth({ measuredFullWidth: 120 }, "dot"), 36);
});

test("icon visibility defaults to hidden in dot and shown in full, with custom overrides and dot content", () => {
  const { resolveIslandShowIcon, resolveDotNoIconContent } = loadJsxModule(
    "features/shell/topbar-plugin-island.jsx",
    {
      AnchoredPopoverPortal: () => null,
      computeAnchoredBounds: () => ({ left: 0, top: 52, originX: 160, width: 320, portalTheme: {} }),
      PluginFrontendService: {},
      PluginView: () => null,
      pluginLocalizedField: () => "",
      wbcSetPluginViewDrag: () => {},
      pluginIslandGlyph: () => null,
    },
  );

  // Default: dot hides logo, full shows logo
  assert.equal(resolveIslandShowIcon({}, null, "dot"), false);
  assert.equal(resolveIslandShowIcon({}, null, "full"), true);

  // Per-mode declaration overrides
  assert.equal(resolveIslandShowIcon({ show_icon: { dot: true, full: false } }, null, "dot"), true);
  assert.equal(resolveIslandShowIcon({ show_icon: { dot: true, full: false } }, null, "full"), false);

  // Runtime state override wins
  assert.equal(resolveIslandShowIcon({ show_icon: true }, { show_icon: false }, "full"), false);
  assert.equal(resolveIslandShowIcon({ show_icon: false }, { show_icon: true }, "dot"), true);

  // Dot mode content precedence: dotLabel -> indicator -> badge/label -> icon fallback
  assert.deepEqual({ ...resolveDotNoIconContent({ dotLabel: "99%", badge: "100%" }, {}, "pulse") }, { kind: "text", text: "99%" });
  assert.deepEqual({ ...resolveDotNoIconContent({ dotLabel: "", badge: "100%" }, { progress: 0.5 }, "progress") }, { kind: "indicator", indicator: "progress", progress: 0.5 });
  assert.deepEqual({ ...resolveDotNoIconContent({ dotLabel: "", badge: "99%" }, {}, "none") }, { kind: "text", text: "99%" });
  assert.deepEqual({ ...resolveDotNoIconContent({ dotLabel: "", badge: "" }, {}, "none") }, { kind: "icon" });
});

test("plugin icon catalog includes expanded built-ins and safe custom asset URL builder", () => {
  const iconReg = loadJsxModule("shared/icons/icon-registry.jsx");
  const { PLUGIN_ICON_NAMES, resolvePluginIconAssetUrl } = loadJsxModule(
    "features/shell/plugin-icons.jsx",
    iconReg,
  );
  assert.ok(PLUGIN_ICON_NAMES.length >= 25);
  assert.ok(PLUGIN_ICON_NAMES.includes("gauge"));
  assert.ok(PLUGIN_ICON_NAMES.includes("coins"));
  assert.ok(PLUGIN_ICON_NAMES.includes("cloud-sun"));

  assert.equal(
    resolvePluginIconAssetUrl({ pack_id: "my-pack", icon_asset: "assets/logo.svg" }),
    "/api/plugins/packs/my-pack/assets/assets/logo.svg",
  );
  assert.equal(resolvePluginIconAssetUrl({ pack_id: "my-pack", icon_asset: "../secret.py" }), "");
  assert.equal(resolvePluginIconAssetUrl({ pack_id: "my-pack", icon_asset: "/etc/passwd" }), "");
});

test("plugin_registry_changed SSE event triggers automatic frontend refresh", () => {
  let listener = null;
  let refreshed = 0;
  const { createTopbarIslandStateController } = loadJsxModule(
    "platform/plugin-topbar-islands.jsx",
    {
      window: { CyreneUI: { events: { subscribe: (fn) => { listener = fn; } } } },
      workbenchServices: { api: () => ({ json: () => Promise.resolve({}) }) },
    },
  );
  const ctrl = createTopbarIslandStateController(() => ({ topbarIslandStates: {} }), () => {}, () => { refreshed += 1; });
  ctrl.ensureEventBridge();
  assert.equal(typeof listener, "function");
  listener({ type: "plugin_registry_changed", revision: 42 });
  assert.equal(refreshed, 1);
});

test("right gooey cluster computes lockstep mother width and safe hide geometry across all hide cases", () => {
  const goo = loadJsxModule("features/shell/topbar-right-goo.jsx", {
    PLUGIN_ISLAND_GAP,
    computeRightIslandBudget,
    allocatePluginIslands,
  });

  // Mother capsule width matches chrome (8) + visible slots + separator (7)
  assert.equal(goo.computeMotherCapsuleWidth(62, 54, true, true), 8 + 62 + 7 + 54);
  assert.equal(goo.computeMotherCapsuleWidth(62, 54, true, false), 8 + 62);
  assert.equal(goo.computeMotherCapsuleWidth(62, 54, false, true), 8 + 54);
  assert.equal(goo.computeMotherCapsuleWidth(62, 54, false, false), 0);
  assert.equal(goo.computeMotherCapsuleWidth(0, 54, true, true), 0);

  // Fill blob preserves exact horizontal advance for border & fill layers
  for (const geo of [
    { width: 120, marginLeft: 0, marginRight: 10 },
    { width: 36, marginLeft: 0, marginRight: -36 },
    { width: 36, marginLeft: -36, marginRight: 0 },
    { width: 70, marginLeft: 0, marginRight: 0 },
  ]) {
    const border = goo.buildGooBlobStyle(geo, false);
    const fill = goo.buildGooBlobStyle(geo, true);
    const borderSpan = parseInt(border.marginLeft, 10) + parseInt(border.width, 10) + parseInt(border.marginRight, 10);
    const fillSpan = parseInt(fill.marginLeft, 10) + parseInt(fill.width, 10) + parseInt(fill.marginRight, 10);
    assert.equal(fillSpan, borderSpan);
    assert.equal(parseInt(fill.width, 10), parseInt(border.width, 10) - 2);
  }

  // Case 1: Solo mother hiding (no plugin islands) fades in place without negative margin overshoot
  const soloMotherExit = goo.computeRightClusterLayout(
    [],
    { phase: "exiting", mode: "solo", showTerminal: true, showPlugins: false },
    70,
  );
  assert.equal(soloMotherExit.soloState, "exiting");
  assert.equal(soloMotherExit.mother.visualPhase, "solo-exiting");
  assert.equal(soloMotherExit.mother.width, 70);
  assert.equal(soloMotherExit.mother.marginLeft, 0);
  assert.equal(soloMotherExit.mother.marginRight, 0);

  // Case 2: Mother hiding with docked plugin island merges leftward into the island and drops island's right gap
  const motherMergeLeft = goo.computeRightClusterLayout(
    [{ key: "a/1", phase: "split", slotWidthPx: 96 }],
    { phase: "exiting", mode: "merge-left", showTerminal: true, showPlugins: false },
    70,
  );
  assert.equal(motherMergeLeft.soloState, "idle");
  assert.equal(motherMergeLeft.slots[0].marginRight, 0);
  assert.equal(motherMergeLeft.mother.visualPhase, "merged");
  assert.equal(motherMergeLeft.mother.width, 36);
  assert.equal(motherMergeLeft.mother.marginLeft, -36);

  // Case 3: Mother re-entering from plugin island keeps island gap at 0 until visible
  const motherEnterLeft = goo.computeRightClusterLayout(
    [{ key: "a/1", phase: "split", slotWidthPx: 96 }],
    { phase: "entering", mode: "merge-left", showTerminal: true, showPlugins: false },
    70,
  );
  assert.equal(motherEnterLeft.slots[0].marginRight, 0);
  assert.equal(motherEnterLeft.mother.marginLeft, -36);

  // Case 4: Solo plugin island hiding (no mother) exits in place instead of sticking 36px over avatar
  const soloIslandExit = goo.computeRightClusterLayout(
    [{ key: "a/1", phase: "merging", slotWidthPx: 96 }],
    { phase: "hidden", mode: "solo", showTerminal: false, showPlugins: false },
    0,
  );
  assert.equal(soloIslandExit.soloState, "exiting");
  assert.equal(soloIslandExit.slots[0].visualPhase, "solo-exiting");
  assert.equal(soloIslandExit.slots[0].width, 96);
  assert.equal(soloIslandExit.slots[0].marginRight, 0);

  // Case 5: Rightmost plugin island hiding with no mother but a left island merges leftward into left island
  const leftMergeIsland = goo.computeRightClusterLayout(
    [
      { key: "a/1", phase: "split", slotWidthPx: 96 },
      { key: "b/2", phase: "merging", slotWidthPx: 88 },
    ],
    { phase: "hidden", mode: "solo", showTerminal: false, showPlugins: false },
    0,
  );
  assert.equal(leftMergeIsland.soloState, "idle");
  assert.equal(leftMergeIsland.slots[0].marginRight, 0);
  assert.equal(leftMergeIsland.slots[1].visualPhase, "merged");
  assert.equal(leftMergeIsland.slots[1].marginLeft, -36);
  assert.equal(leftMergeIsland.slots[1].marginRight, 0);

  // Staggered merges keep independent removeAt deadlines
  const firstHide = goo.reconcileAnimatedSlots(
    [
      { key: "a/1", phase: "split", slotWidthPx: 96, removeAt: 0 },
      { key: "b/2", phase: "split", slotWidthPx: 88, removeAt: 0 },
    ],
    [{ key: "b/2", slotWidthPx: 88 }],
    false,
    true,
    1000,
  );
  const secondHide = goo.reconcileAnimatedSlots(firstHide, [], false, true, 1200);
  const slotA = secondHide.find((s) => s.key === "a/1");
  const slotB = secondHide.find((s) => s.key === "b/2");
  assert.equal(slotA.removeAt, 1420);
  assert.equal(slotB.removeAt, 1620);
});
