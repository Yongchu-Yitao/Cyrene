import assert from "node:assert/strict"
import test from "node:test"
import {
  wbcBuildSelectionContextFromText,
  wbcBuildViewerSelectionFile,
  wbcClampPopoverPosition,
  wbcFormatViewerLocator,
  wbcNormalizeViewerSelection,
  wbcRectsIntersect,
  wbcViewerFileFormat,
  wbcViewerSelectionSummaryText,
  wbcViewerSelectionVisualImages,
} from "./viewer-selection-model.mjs"
import { requiresVisionModel } from "./composer-vision.mjs"
import { wbcHtmlSelectionBridgeScript } from "./viewer-html-bridge.mjs"

test("wbcViewerFileFormat classifies all 7 viewer formats", () => {
  assert.equal(wbcViewerFileFormat({ name: "paper.pdf" }), "pdf")
  assert.equal(wbcViewerFileFormat({ name: "main.py" }), "code")
  assert.equal(wbcViewerFileFormat({ name: "README.md" }), "markdown")
  assert.equal(wbcViewerFileFormat({ name: "index.html" }), "html")
  assert.equal(wbcViewerFileFormat({ name: "report.docx" }), "docx")
  assert.equal(wbcViewerFileFormat({ name: "deck.pptx" }), "pptx")
  assert.equal(wbcViewerFileFormat({ name: "diagram.png" }), "image")
  assert.equal(wbcViewerFileFormat({ name: "blob", content_type: "image/webp" }), "image")
})

test("wbcBuildViewerSelectionFile strips absolute paths and keeps relative workspace paths", () => {
  const ws = wbcBuildViewerSelectionFile({ name: "app.py", path: "src/app.py", projectId: "p1" })
  assert.equal(ws.path, "src/app.py")
  assert.equal(ws.sourceKind, "workspace")

  const unixAbs = wbcBuildViewerSelectionFile({ name: "secret.txt", path: "/Users/alice/secret.txt" })
  assert.equal(unixAbs.path, undefined)

  const winAbs = wbcBuildViewerSelectionFile({ name: "secret.txt", path: "C:\\Users\\alice\\secret.txt" })
  assert.equal(winAbs.path, undefined)
})

test("wbcNormalizeViewerSelection validates, clamps bbox, and rejects empty selections", () => {
  assert.equal(wbcNormalizeViewerSelection({ file: { name: "a.md" } }), null)
  const sel = wbcNormalizeViewerSelection({
    kind: "region",
    file: { name: "paper.pdf" },
    locator: { page: 2, bbox: { x: -0.5, y: 0.25, w: 1.5, h: 0.5 } },
    selectedText: "  hello world  ",
    components: [{ kind: "figure", page: 2, bbox: { x: 0.1, y: 0.2, w: 0.3, h: 0.4 } }],
    note: "  adjust legend  ",
  })
  assert.equal(sel.kind, "region")
  assert.equal(sel.selectedText, "hello world")
  assert.equal(sel.note, "adjust legend")
  assert.deepEqual(sel.locator.bbox, { x: 0, y: 0.25, w: 1, h: 0.5 })
  assert.equal(sel.components.length, 1)
})

test("wbcFormatViewerLocator formats concise labels without raw percentage coordinates", () => {
  const pdfLabel = wbcFormatViewerLocator({
    locator: { page: 1, pages: [1, 2], bbox: { x: 0.65, y: 0.15, w: 0.31, h: 0.41 } },
  })
  assert.equal(pdfLabel, "Pages 1–2")
  assert.equal(pdfLabel.includes("%"), false)

  const codeLabel = wbcFormatViewerLocator({
    locator: { startLine: 12, endLine: 18, heading: "def compute()" },
  })
  assert.equal(codeLabel, "L12–L18 · def compute()")

  const slideLabel = wbcFormatViewerLocator({ locator: { slide: 4 } })
  assert.equal(slideLabel, "Slide 4")

  assert.equal(wbcViewerSelectionSummaryText({ kind: "region", locator: { page: 1 } }), "Selected region")
})

test("wbcClampPopoverPosition keeps popovers strictly inside stage bounds on every edge", () => {
  const bounds = { left: 100, top: 60, right: 600, bottom: 500 }
  // Near right edge
  const rightPos = wbcClampPopoverPosition(
    { left: 560, top: 200, right: 590, bottom: 220, width: 30, height: 20 },
    bounds,
    360,
    200,
    10
  )
  assert.ok(rightPos.left >= bounds.left + 12)
  assert.ok(rightPos.left + 360 <= bounds.right - 12)

  // Near bottom edge -> flips above
  const bottomPos = wbcClampPopoverPosition(
    { left: 300, top: 450, right: 380, bottom: 480, width: 80, height: 30 },
    bounds,
    300,
    180,
    10
  )
  assert.equal(bottomPos.placement, "above")
  assert.ok(bottomPos.top >= bounds.top + 12)
  assert.ok(bottomPos.top + 180 <= bounds.bottom - 12)
})

test("cropped region visualAttachment triggers requiresVisionModel for non-vision models", () => {
  const visuals = wbcViewerSelectionVisualImages([
    {
      id: "v1",
      kind: "region",
      visualAttachment: { id: "crop.png", name: "crop.png", kind: "image", content_type: "image/png", url: "/api/workbench/uploads/crop.png" },
    },
  ])
  assert.equal(visuals.length, 1)
  assert.equal(requiresVisionModel(visuals, { capabilities: ["chat"] }, true), true)
  assert.equal(requiresVisionModel(visuals, { capabilities: ["chat", "vision"] }, true), false)
})

test("geometry & text context helpers and HTML bridge nonce script", () => {
  assert.equal(wbcRectsIntersect({ left: 0, top: 0, right: 10, bottom: 10 }, { left: 5, top: 5, right: 15, bottom: 15 }), true)
  assert.equal(wbcRectsIntersect({ left: 0, top: 0, right: 10, bottom: 10 }, { left: 12, top: 0, right: 20, bottom: 10 }), false)

  const ctx = wbcBuildSelectionContextFromText("alpha beta gamma delta", 6, 10, 10)
  assert.equal(ctx.beforeContext, "alpha")
  assert.equal(ctx.afterContext, "gamma del")

  const script = wbcHtmlSelectionBridgeScript("nonce_abc123")
  assert.ok(script.includes("nonce_abc123"))
  assert.ok(script.includes("cyrene-html-marquee-analyze"))
  assert.ok(script.includes("cyrene-html-selection"))
})
