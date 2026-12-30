import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import test from "node:test"
import vm from "node:vm"
import React from "react"
import { transformSync } from "esbuild"

function load(name, dependencies = {}) {
  const source = readFileSync(new URL(name, import.meta.url), "utf8")
  const context = {
    module: { exports: {} }, React, Image: function () {},
    window: { CyreneUI: { register: () => ({}) } },
    require: () => dependencies,
  }
  vm.runInNewContext(transformSync(source, { loader: "jsx", format: "cjs" }).code, context)
  return context.module.exports
}
const drag = load("./drag-layout.jsx")
const { wbcPaneWorkspacePresentation: presentation } = load("./pane-workspace.jsx", drag)
const { wbcHandlePaneDrop: drop } = load("./pane-drop-controller.jsx", drag)
const { WbcPaneCardFrame: frame, WbcPaneAxisDropLayer: axisLayer } = load("./split-pane.jsx", {
  wbcT: (_key, fallback) => fallback,
})
const main = { id: "chat:main", kind: "chat", payload: "main", ownerChatId: "main" }
const secondary = { id: "chat:second", kind: "chat", payload: "second", ownerChatId: "second" }
const layout = () => ({ left: [main], right: [] })

for (const docked of [true, false]) {
  test(`single conversation uses ${docked ? "context tracks" : "card targets"} when docked context is ${docked ? "visible" : "absent"}`, () => {
    const state = presentation(layout(), "", true, false, "main", docked)
    assert.equal(state.singlePaneDropUsesContextTracks, docked)
    assert.equal(state.singlePaneContextDropActive, docked)
    assert.equal(state.paneDropSessionActive, true)
  })
}

for (const edge of ["left", "right", "top", "bottom", "replace"]) {
  test(`hidden context: ${edge} card sensor commits its displayed action`, () => {
    let current = layout()
    const context = {
      activeChatIdRef: { current: "main" }, paneCardDragImageCleanupRef: { current: null },
      paneLayoutFor: () => current,
      updatePaneLayout: update => { current = update(current) },
      selectChat: id => { current = { selectedChat: id } },
      setPaneCardDragId() {}, setResourceDragSession() {}, setChatDragKind() {}, setPaneDropTarget() {},
    }
    const event = {
      preventDefault() {}, stopPropagation() {},
      dataTransfer: {
        types: [drag.WBC_CHAT_DRAG_MIME],
        getData: mime => mime === drag.WBC_CHAT_DRAG_MIME
          ? JSON.stringify({ kind: "chat", id: "incoming" }) : "",
      },
    }
    const tree = frame({
      card: main, dropKey: main.id, dropEnabled: true, axisEnabled: true,
      onDropOver: (_event, cardId, hoveredEdge) => { context.paneDropTarget = { cardId, edge: hoveredEdge } },
      onDrop: (event, cardId, edge) => drop(context, event, cardId, edge),
    })
    const layer = React.Children.toArray(tree.props.children).find(child => child.props.className?.includes("drop-layer"))
    const surface = layer.props.children.type(layer.props.children.props)
    const sensor = React.Children.toArray(surface.props.children).find(child => child.props.className === `wbc-pane-card-axis-sensor ${edge}`)
    assert.ok(sensor)
    sensor.props.onDragOver(event)
    sensor.props.onDrop(event)
    if (edge === "replace") assert.equal(current.selectedChat, "incoming")
    else if (edge === "left" || edge === "right") {
      assert.equal(current[edge][0].payload, "incoming")
      assert.equal(current[edge === "left" ? "right" : "left"][0].payload, "main")
    } else {
      assert.equal(current.left[edge === "top" ? 0 : 1].payload, "incoming")
      assert.equal(current.right.length, 0)
    }
  })
}

test("single-column vertical pair activates external axis drop only when second column is empty", () => {
  const verticalPair = { left: [main, secondary], right: [], leftRatio: 0.35, rightRatio: 0.5 }
  const twoColumns = { left: [main], right: [secondary], leftRatio: 0.5, rightRatio: 0.5 }
  assert.equal(presentation(verticalPair, "", false, true, "main", false).singleColumnExternalAxisDrop, true)
  assert.equal(presentation(verticalPair, "", true, false, "main", false).singleColumnExternalAxisDrop, true)
  assert.equal(presentation(verticalPair, main.id, false, false, "main", false).singleColumnExternalAxisDrop, false)
  assert.equal(presentation(twoColumns, "", false, true, "main", false).singleColumnExternalAxisDrop, false)
})

for (const edge of ["left", "right"]) {
  test(`single-column vertical pair: external resource drop on ${edge} axis sensor creates a second column`, () => {
    let current = { left: [main, secondary], right: [], leftRatio: 0.35, rightRatio: 0.5 }
    const file = { name: "main.pdf", path: "main.pdf", url: "/files/main.pdf" }
    const context = {
      activeChatIdRef: { current: "main" }, paneCardDragImageCleanupRef: { current: null },
      paneLayoutFor: () => current,
      paneContentCard: (kind, payload, ownerChatId) => drag.wbcPaneCard(kind, payload, { ownerChatId }),
      updatePaneLayout: update => { current = update(current) },
      selectChat() {},
      setPaneCardDragId() {}, setResourceDragSession() {}, setChatDragKind() {}, setPaneDropTarget() {},
    }
    const event = {
      preventDefault() {}, stopPropagation() {},
      dataTransfer: {
        types: [drag.WBC_RESOURCE_DRAG_MIME],
        getData: mime => mime === drag.WBC_RESOURCE_DRAG_MIME
          ? JSON.stringify({ kind: "file", file }) : "",
      },
    }
    const tree = axisLayer({
      anchorCardId: main.id,
      interactive: true,
      dropTarget: null,
      onDropOver: (_event, cardId, hoveredEdge, dropKey) => {
        context.paneDropTarget = { cardId, dropKey, edge: hoveredEdge }
      },
      onDrop: (dropEvent, cardId, dropEdge) => drop(context, dropEvent, cardId, dropEdge),
    })
    const sensors = React.Children.toArray(tree.props.children).flatMap(child =>
      child && child.type === React.Fragment ? React.Children.toArray(child.props.children) : [child]
    )
    const sensor = sensors.find(child => child && child.props && child.props.className === `wbc-pane-axis-drop-sensor ${edge}`)
    assert.ok(sensor)
    sensor.props.onDragOver(event)
    sensor.props.onDrop(event)
    if (edge === "right") {
      assert.deepEqual(current.left.map(card => card.id), [main.id, secondary.id])
      assert.equal(current.right.length, 1)
      assert.equal(current.right[0].kind, "file")
      assert.equal(current.right[0].payload.name, "main.pdf")
      assert.equal(current.leftRatio, 0.35)
    } else {
      assert.equal(current.left.length, 1)
      assert.equal(current.left[0].kind, "file")
      assert.equal(current.left[0].payload.name, "main.pdf")
      assert.deepEqual(current.right.map(card => card.id), [main.id, secondary.id])
      assert.equal(current.rightRatio, 0.35)
    }
  })
}

test("empty new-conversation workspace opens dropped project file in project pane workspace", () => {
  let current = { left: [], right: [], leftRatio: 0.5, rightRatio: 0.5 }
  let ownerWritten = ""
  let activatedProjectWorkspace = false
  const file = { name: "notes.md", path: "notes.md", url: "/files/notes.md" }
  const context = {
    activeChatIdRef: { current: "" }, paneCardDragImageCleanupRef: { current: null },
    projectPaneOwnerKey: () => "project:demo",
    paneLayoutFor: () => current,
    paneContentCard: (kind, payload, ownerChatId) => drag.wbcPaneCard(kind, payload, { ownerChatId: ownerChatId || "project:demo" }),
    updatePaneLayout: (update, ownerId) => { ownerWritten = ownerId || ""; current = update(current) },
    activateProjectPaneWorkspace: () => { activatedProjectWorkspace = true },
    selectChat() {},
    setPaneCardDragId() {}, setResourceDragSession() {}, setChatDragKind() {}, setPaneDropTarget() {},
  }
  const event = {
    preventDefault() {}, stopPropagation() {},
    dataTransfer: {
      types: [drag.WBC_RESOURCE_DRAG_MIME],
      getData: mime => mime === drag.WBC_RESOURCE_DRAG_MIME
        ? JSON.stringify({ kind: "file", file }) : "",
    },
  }
  drop(context, event, "new-conversation", "replace")
  assert.equal(ownerWritten, "project:demo")
  assert.equal(activatedProjectWorkspace, true)
  assert.equal(current.left.length, 1)
  assert.equal(current.left[0].kind, "file")
  assert.equal(current.left[0].payload.name, "notes.md")
})

test("empty new-conversation workspace selects dropped conversation", () => {
  const current = { left: [], right: [], leftRatio: 0.5, rightRatio: 0.5 }
  let selectedChat = ""
  const context = {
    activeChatIdRef: { current: "" }, paneCardDragImageCleanupRef: { current: null },
    projectPaneOwnerKey: () => "project:demo",
    paneLayoutFor: () => current,
    updatePaneLayout() { throw new Error("should select chat instead of updating empty layout") },
    selectChat: id => { selectedChat = id },
    setPaneCardDragId() {}, setResourceDragSession() {}, setChatDragKind() {}, setPaneDropTarget() {},
  }
  const event = {
    preventDefault() {}, stopPropagation() {},
    dataTransfer: {
      types: [drag.WBC_CHAT_DRAG_MIME],
      getData: mime => mime === drag.WBC_CHAT_DRAG_MIME
        ? JSON.stringify({ kind: "chat", id: "chat-42" }) : "",
    },
  }
  drop(context, event, "new-conversation", "replace")
  assert.equal(selectedChat, "chat-42")
})
