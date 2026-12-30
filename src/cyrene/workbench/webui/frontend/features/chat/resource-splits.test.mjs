import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import test from "node:test"
import vm from "node:vm"
import { transformSync } from "esbuild"
import React from "react"
import { canShowInlineBrowserPicker, ensurePickerItems, splitPickerButtonProps } from "./split-picker-helpers.mjs"

const splitPickerHelpers = { canShowInlineBrowserPicker, ensurePickerItems, splitPickerButtonProps }

function loadModule(relativePath, overrides = {}) {
  const source = readFileSync(new URL(relativePath, import.meta.url), "utf8")
  const { code } = transformSync(source, { loader: "jsx", format: "cjs" })
  const dependencies = new Proxy(overrides, {
    get: (target, key) => (key in target ? target[key] : () => null),
  })
  const context = {
    module: { exports: {} },
    require: name => (name.includes("split-picker-helpers") ? splitPickerHelpers : dependencies),
    React,
    setTimeout,
    clearTimeout,
  }
  vm.runInNewContext(code, context)
  return context.module.exports
}

function findAll(element, predicate, out = []) {
  if (!React.isValidElement(element)) return out
  if (predicate(element)) out.push(element)
  for (const child of React.Children.toArray(element.props.children)) {
    findAll(child, predicate, out)
  }
  return out
}

test("wbcArtifactPickerItems always includes the currently open file regardless of source", () => {
  const { wbcArtifactPickerItems } = loadModule("./resource-splits.jsx")
  const pdf = { name: "main.pdf", url: "/api/files/main.pdf", source: "assistant-task" }
  const note = { name: "notes.md", url: "/api/files/notes.md", source: "agent" }

  assert.deepEqual(
    Array.from(wbcArtifactPickerItems(pdf, []), item => item.file.name),
    ["main.pdf"],
  )
  assert.deepEqual(
    Array.from(wbcArtifactPickerItems(pdf, [{ file: note, role: "assistant" }]), item => item.file.name),
    ["main.pdf", "notes.md"],
  )
  assert.deepEqual(
    Array.from(wbcArtifactPickerItems(pdf, [
      { file: note, role: "assistant" },
      { file: pdf, role: "assistant" },
      { file: pdf, role: "assistant" },
    ]), item => item.file.name),
    ["notes.md", "main.pdf"],
  )
})

test("WbcArtifactSplit renders the open picker menu with the active file even when items is empty", () => {
  const { WbcSplitPickerMenu } = loadModule("./runtime-timeline.jsx", {
    useWbcState: initial => [initial, () => {}],
    useWbcEffect: () => {},
  })
  let stateIndex = 0
  const { WbcArtifactSplit } = loadModule("./resource-splits.jsx", {
    WBC_ICONS: { chevronRight: ">", x: "x", file: "f", openExternal: "↗" },
    WbcSplitPickerMenu,
    useWbcState(initial) {
      const overrides = [true]
      return [stateIndex < overrides.length ? overrides[stateIndex++] : initial, () => {}]
    },
    useWbcRef: current => ({ current }),
    useWbcEffect: () => {},
    wbcFileViewKind: () => "pdf",
    wbcT: (_key, fallback) => fallback,
    wbcCanOpenExternally: () => true,
    wbcDownloadLink: () => null,
    fileSurfaceContextProps: () => ({}),
    PluginFrontendService: { fileTypeFor: () => null },
    WbcViewerTab: () => null,
  })

  const tree = WbcArtifactSplit({
    file: { name: "main.pdf", url: "/api/files/main.pdf" },
    items: [],
    label: "Viewer",
    onSelect: () => {},
    onClose: () => {},
  })
  const menus = findAll(tree, el => el.type === WbcSplitPickerMenu)
  assert.equal(menus.length, 1)
  const options = findAll(menus[0], el => el.type === "button" && el.props.role === "option")
  assert.equal(options.length, 1)
  assert.equal(options[0].props["aria-selected"], true)
  const renderedMenu = WbcSplitPickerMenu(menus[0].props)
  assert.ok(renderedMenu)
  assert.equal(renderedMenu.props.className, "wbc-side-agent-split-menu open")
})

test("WbcSplitPickerMenu does not render an empty menu shell when it has no items", () => {
  const { WbcSplitPickerMenu } = loadModule("./runtime-timeline.jsx", {
    useWbcState: initial => [initial, () => {}],
    useWbcEffect: () => {},
  })
  assert.equal(WbcSplitPickerMenu({ open: true, role: "listbox", children: [] }), null)
  const populated = WbcSplitPickerMenu({
    open: true,
    role: "listbox",
    children: [React.createElement("button", { key: "1" }, "main.pdf")],
  })
  assert.ok(populated)
  assert.equal(populated.props.className, "wbc-side-agent-split-menu open")
})

test("change, map, browser, and side-chat pickers retain the active item when lists are empty", () => {
  const { wbcChangePickerFiles, wbcMapPickerItems, wbcResolveBrowserSplitTabs } = loadModule("./resource-splits.jsx")
  const { wbcSideChatPickerItems } = loadModule("../side-chat/side-chat-pane.jsx")

  assert.deepEqual(
    Array.from(wbcChangePickerFiles({ path: "src/app.js", files: [] }), item => item.path),
    ["src/app.js"],
  )
  assert.deepEqual(
    Array.from(wbcChangePickerFiles({
      path: "src/app.js",
      files: [{ path: "src/a.js" }, { path: "src/app.js" }, { path: "src/app.js" }],
    }), item => item.path),
    ["src/a.js", "src/app.js"],
  )

  const pin = { kind: "pin", id: "p1", name: "Tokyo" }
  const route = { kind: "route", id: "r1", from_name: "A", to_name: "B" }
  assert.deepEqual(
    Array.from(wbcMapPickerItems(pin, []), item => item.id),
    ["p1"],
  )
  assert.deepEqual(
    Array.from(wbcMapPickerItems(pin, [route, pin, pin]), item => item.id),
    ["r1", "p1"],
  )

  const resolvedBrowser = wbcResolveBrowserSplitTabs(
    { tabs: [], activeTab: { id: "tab-1", title: "Docs" } },
    [],
    null,
    "tab-1",
  )
  assert.deepEqual(Array.from(resolvedBrowser.liveTabs, tab => tab.id), ["tab-1"])

  const draftSideChat = { id: "sc-1", title: "Question" }
  assert.deepEqual(
    Array.from(wbcSideChatPickerItems(draftSideChat, []), item => item.id),
    ["sc-1"],
  )
  assert.deepEqual(
    Array.from(wbcSideChatPickerItems(draftSideChat, [{ id: "sc-2" }, draftSideChat]), item => item.id),
    ["sc-2", "sc-1"],
  )
})

test("WbcMapSplit includes the focused item while loading and dismisses on outside pointerdown", () => {
  const listeners = new Map()
  const doc = {
    addEventListener: (type, fn) => listeners.set(type, fn),
    removeEventListener: type => listeners.delete(type),
  }
  const source = readFileSync(new URL("./resource-splits.jsx", import.meta.url), "utf8")
  const { code } = transformSync(source, { loader: "jsx", format: "cjs" })
  const { WbcSplitPickerMenu } = loadModule("./runtime-timeline.jsx", {
    useWbcState: initial => [initial, () => {}],
    useWbcEffect: () => {},
  })
  let openState = true
  const wrapNode = { contains: target => target === "inside" }
  const deps = new Proxy({
    WBC_ICONS: { chevronRight: ">", x: "x" },
    WBC_SIDE_TAB_ICONS: { map: "m" },
    WbcSplitPickerMenu,
    useWbcState: () => [openState, next => { openState = typeof next === "function" ? next(openState) : next }],
    useWbcRef: () => ({ current: wrapNode }),
    useWbcEffect: fn => { fn() },
    wbcT: (_key, fallback) => fallback,
    WbcMapTab: () => null,
  }, { get: (target, key) => (key in target ? target[key] : () => null) })
  const context = {
    module: { exports: {} },
    require: name => (name.includes("split-picker-helpers") ? splitPickerHelpers : deps),
    React,
    document: doc,
  }
  vm.runInNewContext(code, context)

  const tree = context.module.exports.WbcMapSplit({
    chatId: "chat-1",
    item: { kind: "pin", id: "p1", name: "Tokyo" },
    items: [],
    onSelect: () => {},
    onClose: () => {},
  })
  const menus = findAll(tree, el => el.type === WbcSplitPickerMenu)
  assert.equal(menus.length, 1)
  const options = findAll(menus[0], el => el.type === "button" && el.props.role === "option")
  assert.equal(options.length, 1)
  assert.equal(options[0].props["aria-selected"], true)

  listeners.get("pointerdown")({ target: "inside" })
  assert.equal(openState, true)
  listeners.get("pointerdown")({ target: "outside" })
  assert.equal(openState, false)
})
