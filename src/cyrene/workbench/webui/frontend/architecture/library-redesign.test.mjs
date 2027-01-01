import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { transformSync } from "esbuild";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND = path.resolve(HERE, "..");

let cachedLibraryUi = null;
let useStateImpl = (init) => [typeof init === "function" ? init() : init, () => {}];
async function loadLibraryUi() {
  if (cachedLibraryUi) return cachedLibraryUi;
  globalThis.React = {
    createElement: (type, props, ...children) => ({ type, props, children }),
    Fragment: Symbol.for("react.fragment"),
    useState: (init) => useStateImpl(init),
    useEffect: () => {},
    useRef: (init) => ({ current: init }),
  };
  const source = fs.readFileSync(path.join(FRONTEND, "features/knowledge/library-ui.jsx"), "utf8");
  const { code } = transformSync(source, { loader: "jsx", format: "esm" });
  const encoded = Buffer.from(code, "utf8").toString("base64");
  cachedLibraryUi = await import(`data:text/javascript;base64,${encoded}`);
  return cachedLibraryUi;
}

function fakeL(_key, fallback, params) {
  let out = String(fallback || "");
  if (params) {
    for (const [k, v] of Object.entries(params)) {
      out = out.replace(`{${k}}`, String(v));
    }
  }
  return out;
}

test("libraryWriteClipboard falls back cleanly across Electron bridge, Web Clipboard, and execCommand", async () => {
  const { libraryWriteClipboard } = await loadLibraryUi();
  const prevWindow = globalThis.window;
  const prevNavigator = globalThis.navigator;
  const prevDocument = globalThis.document;

  try {
    // Tier 1: Electron native bridge succeeds
    let nativeText = "";
    globalThis.window = { cyrene: { writeClipboardText: async (txt) => { nativeText = txt; return true; } } };
    assert.equal(await libraryWriteClipboard("10.1000/test-doi"), true);
    assert.equal(nativeText, "10.1000/test-doi");

    // Tier 2: Native returns false -> Web Clipboard succeeds
    let webText = "";
    globalThis.window = { cyrene: { writeClipboardText: async () => false } };
    Object.defineProperty(globalThis, "navigator", {
      configurable: true,
      value: { clipboard: { writeText: async (txt) => { webText = txt; } } },
    });
    assert.equal(await libraryWriteClipboard("echo2gaussian2026"), true);
    assert.equal(webText, "echo2gaussian2026");

    // Tier 3: Web Clipboard throws -> execCommand fallback succeeds
    let execCalled = false;
    globalThis.window = {};
    Object.defineProperty(globalThis, "navigator", {
      configurable: true,
      value: { clipboard: { writeText: async () => { throw new Error("denied"); } } },
    });
    const fakeNode = {
      value: "",
      style: {},
      setAttribute() {},
      focus() {},
      select() {},
    };
    globalThis.document = {
      createElement: () => fakeNode,
      body: { appendChild() {}, removeChild() {} },
      execCommand: (cmd) => { execCalled = cmd === "copy"; return true; },
    };
    assert.equal(await libraryWriteClipboard("fallback-value"), true);
    assert.equal(execCalled, true);
    assert.equal(fakeNode.value, "fallback-value");
    assert.equal(await libraryWriteClipboard(""), false);
  } finally {
    globalThis.window = prevWindow;
    if (prevNavigator !== undefined) {
      Object.defineProperty(globalThis, "navigator", { configurable: true, value: prevNavigator });
    }
    globalThis.document = prevDocument;
  }
});

test("libraryRightTabDefs formats semantic tones, omits zero counts, and shortens citation styles", async () => {
  const { libraryRightTabDefs, libraryEmbeddingSummary, libraryRightScrollClass } = await loadLibraryUi();
  const item = {
    reading_status: "reading",
    notes: [{ id: "n1" }],
    relations: [],
    attachments: [{ id: "a1", page_count: 14 }],
  };
  const tabs = libraryRightTabDefs({
    item,
    L: fakeL,
    attachment: item.attachments[0],
    typeLabel: "PDF",
    tags: ["3D", "Gaussian"],
    citationStyle: "gb-t-7714-2015-numeric",
  });

  assert.equal(tabs.length, 7);
  const byId = Object.fromEntries(tabs.map((t) => [t.id, t]));
  assert.equal(byId.detail.meta, "Reading");
  assert.equal(byId.detail.metaCls, "is-warn");
  assert.equal(byId.content.meta, "14p");
  assert.equal(byId.notes.meta, "1");
  assert.equal(byId.tags.meta, "2");
  assert.equal(byId.related.meta, "");
  assert.equal(byId.attachments.meta, "1");
  assert.equal(byId.citation.meta, "GB/T");

  const partial = libraryEmbeddingSummary({ state: "partial", compatible_chunks: 12, total_chunks: 30 }, fakeL);
  assert.equal(partial.value, "Partially vectorized · 12/30");
  assert.equal(partial.stripLabel, "Partially vectorized");

  assert.equal(libraryRightScrollClass("attachments", item), "wb-lib-right-scroll has-list-rows");
  assert.equal(libraryRightScrollClass("related", item), "wb-lib-right-scroll");
  assert.equal(libraryRightScrollClass("content", item), "wb-lib-right-scroll has-sticky-head");
});

test("T3 command island disables top frosted veil in table view and preserves A1 accordion spacing contracts", () => {
  const memoryCss = fs.readFileSync(path.join(FRONTEND, "features/memory/memory.css"), "utf8");
  const libraryCss = fs.readFileSync(path.join(FRONTEND, "workbench-library.css"), "utf8");

  assert.match(memoryCss, /\.wb-lib-commandbar:not\(\.is-overlay\)::before\s*\{[^}]*content:\s*none;/);
  assert.match(memoryCss, /\.wb-lib-commandbar\.is-overlay::before\s*\{[^}]*inset:\s*0 0 -4px;/);
  assert.match(libraryCss, /\.wb-lib-main\.is-grid-view \.wb-lib-card-grid\s*\{\s*padding-top:\s*60px;/);
  assert.match(libraryCss, /\.wb-lib-copy-mono-btn\s*\{[^}]*font-size:\s*calc\(12px \* var\(--wb-ui-font-scale, 1\)\) !important;/);
  assert.match(libraryCss, /\.wb-lib-right-scroll\.has-list-rows\s*\{\s*padding-bottom:\s*6px;\s*\}/);
  assert.match(libraryCss, /\.wb-lib-flat-row\s*\{[^}]*margin-inline:\s*-6px;/);
});

test("Schedule and Memory share the T3 command island, 18px/16px surfaces, calm sort, and redesigned vector icon", () => {
  const scheduleJsx = fs.readFileSync(path.join(FRONTEND, "workbench-schedule.jsx"), "utf8");
  const scheduleCss = fs.readFileSync(path.join(FRONTEND, "features/schedule/schedule.css"), "utf8");
  const memoryJsx = fs.readFileSync(path.join(FRONTEND, "workbench-memory.jsx"), "utf8");
  const memoryToolbarJsx = fs.readFileSync(path.join(FRONTEND, "features/memory/memory-toolbar.jsx"), "utf8");
  const memoryCss = fs.readFileSync(path.join(FRONTEND, "features/memory/memory.css"), "utf8");
  const libraryJsx = fs.readFileSync(path.join(FRONTEND, "workbench-library.jsx"), "utf8");

  // Schedule: T3 command island + 18px floating viewport + top breathing room for 07:00
  assert.match(scheduleJsx, /className:\s*"wb-sched-command-island"/);
  assert.match(scheduleJsx, /Math\.max\(0, 7 \* HOUR_PX - 14\)/);
  assert.match(scheduleCss, /\.wb-sched-command-island\s*\{[^}]*border-radius:\s*15px;/);
  assert.match(scheduleCss, /\.wb-sched-viewport\s*\{[^}]*border-radius:\s*var\(--wb-floating-rail-radius,\s*18px\);/);

  // Memory: + New memory moved from rail header into T3 command island; sort stays calm neutral
  assert.doesNotMatch(memoryJsx, /wb-mem-new-btn/);
  assert.match(memoryToolbarJsx, /className:\s*"wb-mem-command-island"/);
  assert.match(memoryToolbarJsx, /"data-tour":\s*"memory_new"/);
  assert.match(memoryToolbarJsx, /className:\s*"wb-mem-new-btn wb-mem-island-add"/);
  assert.match(memoryToolbarJsx, /id:\s*"sort"[\s\S]*highlightActive:\s*false/);
  assert.match(memoryCss, /\.wb-mem-command-island\s*\{[^}]*border-radius:\s*15px;/);
  assert.match(memoryCss, /\.wb-mem-toolbar::before\s*\{[^}]*inset:\s*0 0 -4px;/);
  assert.match(memoryCss, /\.wb-mem-chip\.ghost\s*\{[^}]*border:\s*0;/);

  // Knowledge base: redesigned 4-node semantic waypoints vector icon
  assert.match(libraryJsx, /vector:\s*\[[\s\S]*cx:\s*12,\s*cy:\s*4\.5[\s\S]*M10\.4 6\.1 6\.1 10\.4M6\.7 12h10\.6M17\.9 13\.6 13\.6 17\.9/);

  // Unified island typography & non-shrinking search SVG + Skill Learning single-row island
  const shellCss = fs.readFileSync(path.join(FRONTEND, "features/chat/shell.css"), "utf8");
  const skillViewJsx = fs.readFileSync(path.join(FRONTEND, "features/memory/skill-learning/skill-learning-view.jsx"), "utf8");
  assert.match(shellCss, /\.workbench-shell :is\(\s*\.wb-lib-command-island,\s*\.wb-sched-command-island,\s*\.wb-mem-command-island\s*\)\s*button\s*\{[^}]*font-size:\s*calc\(12\.5px \* var\(--wb-ui-font-scale, 1\)\) !important;/);
  assert.match(shellCss, /\.wb-mem-command-island \.wb-mem-searchbox\s*\)\s*>\s*svg\s*\{[^}]*flex:\s*0 0 15px !important;/);
  assert.match(skillViewJsx, /SkillCommandIsland/);
  assert.doesNotMatch(skillViewJsx, /wb-skill-filter-strip/);
  assert.match(memoryJsx, /wb-mem-project-memory-btn[\s\S]*workbenchChat\.projectMemory/);
  // Command-island search boxes reuse the exact .wbc-search 12px pill recipe and embed counts in placeholders
  assert.match(shellCss, /:is\(\.wb-lib-search,\s*\.wb-mem-searchbox\)\s*\{[^}]*border-radius:\s*12px;[^}]*background:\s*color-mix\(in srgb, var\(--wb-card-bg\) 66%, transparent\);/);
  assert.match(libraryJsx, /library\.searchCountPlaceholder/);
  assert.match(memoryJsx, /memory\.searchCountPlaceholder/);
  assert.match(skillViewJsx, /memory\.skillLearning\.searchCountPlaceholder/);
  assert.doesNotMatch(memoryJsx, /className:\s*"wb-mem-count"/);
  assert.doesNotMatch(skillViewJsx, /className:\s*"wb-mem-count"/);
  // Memory & Skill Learning toolbar stacking context MUST stay above .wb-mem-scrim (z-index: 30)
  const toolbarZ = Number(memoryCss.match(/\.wb-mem-toolbar\s*\{[^}]*z-index:\s*(\d+);/)[1]);
  const scrimZ = Number(memoryCss.match(/\.wb-mem-scrim\s*\{[^}]*z-index:\s*(\d+);/)[1]);
  assert.ok(toolbarZ > scrimZ, `expected .wb-mem-toolbar z-index (${toolbarZ}) > .wb-mem-scrim (${scrimZ})`);
  // Page-enter animation on .wb-mem-main MUST NOT pin a permanent transform stacking context,
  // and command-island menus dismiss on outside pointerdown rather than a sibling scrim covering .wb-mem-main.
  assert.match(shellCss, /wbc-pane-card-settle 360ms cubic-bezier\(\.22, 1\.16, \.36, 1\) backwards;/);
  assert.match(memoryToolbarJsx, /useMenuOutsideDismiss/);
  assert.doesNotMatch(skillViewJsx, /wb-mem-scrim/);
  assert.doesNotMatch(memoryJsx, /wb-mem-scrim/);

  // Project memory rail button matches sibling collapse control (32px, 9px radius, hairline border, card-bg 58%)
  assert.match(shellCss, /\.workbench-shell \.workbench-grid\.integrated-sidebars \.wb-mem-project-memory-btn\s*\{[^}]*height:\s*var\(--wb-rail-toolbar-control-size,\s*32px\);[^}]*border:\s*1px solid color-mix\(in srgb, var\(--wb-line-2\) 72%, transparent\);[^}]*border-radius:\s*9px;/);
  // Detail quick-dock buttons across Knowledge / Memory / Skill Learning / Schedule mirror .wbc-side-split-dock-btn in shell.css
  assert.match(shellCss, /\.workbench-shell \.wb-detail-quick-dock \.wb-detail-quick-dock-btn\s*\{[^}]*min-height:\s*32px;[^}]*border-radius:\s*9px;[^}]*background:\s*var\(--wb-modal-soft\);/);
  const libraryUiJsx = fs.readFileSync(path.join(FRONTEND, "features/knowledge/library-ui.jsx"), "utf8");
  for (const [label, src] of [
    ["library-ui.jsx", libraryUiJsx],
    ["workbench-memory.jsx", memoryJsx],
    ["skill-learning-view.jsx", skillViewJsx],
    ["workbench-schedule.jsx", scheduleJsx],
  ]) {
    assert.match(src, /wb-detail-quick-dock-btn/, `${label} should use shared .wb-detail-quick-dock-btn`);
    assert.match(src, /wb-detail-quick-dock-ico/, `${label} should wrap dock icons in .wb-detail-quick-dock-ico`);
    assert.match(src, /wb-detail-quick-dock-label/, `${label} should wrap dock labels in .wb-detail-quick-dock-label`);
  }
});

test("broken knowledge base images render calm fallback UI in cards and detail preview", async () => {
  const { LibraryCardThumb, LibraryImagePreview, libraryImageRetrySrc } = await loadLibraryUi();

  assert.equal(libraryImageRetrySrc("/api/raw?workspace=p1", 0), "/api/raw?workspace=p1");
  assert.equal(libraryImageRetrySrc("/api/raw?workspace=p1", 2), "/api/raw?workspace=p1&_retry=2");
  assert.equal(libraryImageRetrySrc("/api/raw", 1), "/api/raw?_retry=1");

  const fakeIcon = (name, size) => ({ icon: name, size });
  const prevUseState = useStateImpl;
  try {
    // Card thumb in loading state renders img with onError/onLoad and is-loading class
    let nextCardStatus = "";
    useStateImpl = (init) => [init, (val) => { nextCardStatus = val; }];
    const loadingCard = LibraryCardThumb({
      src: "/api/workbench/library/items/1/raw?workspace=p1",
      alt: "broken.png",
      icon: fakeIcon,
      failedLabel: "Image unavailable",
    });
    assert.equal(loadingCard.props.className, "wb-lib-card-thumb is-loading");
    assert.equal(loadingCard.children[0].type, "img");
    loadingCard.children[0].props.onError();
    assert.equal(nextCardStatus, "error");
    loadingCard.children[0].props.onLoad();
    assert.equal(nextCardStatus, "loaded");

    // Card thumb in error state unmounts raw img and shows broken placeholder
    useStateImpl = () => ["error", () => {}];
    const brokenCard = LibraryCardThumb({
      src: "/api/workbench/library/items/1/raw?workspace=p1",
      alt: "broken.png",
      icon: fakeIcon,
      failedLabel: "Image unavailable",
    });
    assert.equal(brokenCard.props.className, "wb-lib-card-thumb is-broken");
    assert.equal(brokenCard.props["aria-label"], "Image unavailable");
    assert.equal(brokenCard.children[0].children[0].icon, "imageOff");
    assert.equal(brokenCard.children[1].children[0], "Image unavailable");

    // Detail content preview in error state renders fallback card with retry & open file
    let callIndex = 0;
    useStateImpl = () => {
      callIndex += 1;
      return callIndex === 1 ? [0, () => {}] : ["error", () => {}];
    };
    const brokenPreview = LibraryImagePreview({
      src: "/api/workbench/library/items/1/raw?workspace=p1",
      alt: "broken.png",
      filename: "broken.png",
      L: fakeL,
      icon: fakeIcon,
    });
    assert.equal(brokenPreview.type, "figure");
    assert.equal(brokenPreview.props.className, "wb-lib-media-preview image is-broken");
    assert.equal(brokenPreview.children[0].props.className, "wb-lib-media-fallback is-image-error");
    assert.equal(brokenPreview.children[1].children[0], "broken.png");
  } finally {
    useStateImpl = prevUseState;
  }

  const libraryJsx = fs.readFileSync(path.join(FRONTEND, "workbench-library.jsx"), "utf8");
  const libraryCss = fs.readFileSync(path.join(FRONTEND, "workbench-library.css"), "utf8");
  assert.match(libraryJsx, /h\(LibraryCardThumb,/);
  assert.match(libraryJsx, /h\(LibraryImagePreview,/);
  assert.match(libraryJsx, /imageOff:/);
  assert.match(libraryCss, /\.wb-lib-card-thumb\.is-broken\s*\{/);
  assert.match(libraryCss, /\.wb-lib-media-fallback\.is-image-error\s*\{/);
});
