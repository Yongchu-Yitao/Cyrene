from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
BUILD_SCRIPT = ROOT / "src" / "cyrene" / "workbench" / "webui" / "build-jsx.mjs"
PDFJS_ASSETS = ROOT / "src" / "cyrene" / "workbench" / "webui" / "static" / "app" / "pdfjs"
PDFJS_SETUP = ROOT / "src" / "cyrene" / "workbench" / "webui" / "frontend" / "shared" / "pdf" / "bridge.jsx"


def test_pdfjs_build_uses_legacy_assets_for_every_javascript_context():
    source = BUILD_SCRIPT.read_text(encoding="utf-8")

    assert "['legacy/build/pdf.min.mjs', 'pdf.min.js']" in source
    assert "['legacy/build/pdf.worker.mjs', 'pdf.worker.min.js']" in source
    assert "['legacy/web/pdf_viewer.mjs', 'pdf_viewer.js']" in source


def test_built_pdfjs_assets_include_collection_compatibility_code():
    for filename in ("pdf.min.js", "pdf.worker.min.js", "pdf_viewer.js"):
        source = (PDFJS_ASSETS / filename).read_text(encoding="utf-8")
        for collection in ("Map", "WeakMap"):
            assert re.search(
                rf"target:\s*[\"']{collection}[\"'].*?"
                r"getOrInsertComputed:\s*function getOrInsertComputed",
                source,
                re.DOTALL,
            )


def test_pdf_loader_uses_pdfjs_streaming_and_abortable_loading_task():
    source = PDFJS_SETUP.read_text(encoding="utf-8")

    assert "pdfjsLib.getDocument({" in source
    assert "url: url" in source
    assert "withCredentials: true" in source
    assert "loadingTask.destroy()" in source
    assert "signal.addEventListener('abort', abortLoading" in source
    assert "fetch(url" not in source


def test_pdf_viewer_defers_open_transition_and_batches_selection_sanitizer():
    source = PDFJS_SETUP.read_text(encoding="utf-8")

    assert "abortSignal: viewerAbort.signal" in source
    assert "container.style.contain = 'strict';" in source
    for resize_class in (
        "wbc-resizing-side-agent",
        "wbc-resizing-pane-column",
        "wbc-resizing-pane-row",
        "wb-col-resizing",
    ):
        assert resize_class in source
    assert "waitForLayoutTransition(" in source
    assert "anim.transitionProperty === 'grid-template-columns'" in source
    assert "window.addEventListener('workbench:right-resize', onRightResize)" in source
    # Phase 2 DOM writes must stay separate from Phase 1 reads in sanitizePage.
    sanitizer_body = source.split("function sanitizePage(pageNumber)", 1)[1].split("function onTextLayerRendered", 1)[0]
    assert sanitizer_body.index("getComputedStyle") < sanitizer_body.index(".style.zIndex = '0'")
    assert sanitizer_body.index("getBoundingClientRect") < sanitizer_body.index(".style.zIndex = '0'")


def test_built_pdf_viewer_does_not_mutate_root_container_height_variable():
    viewer_bundle = (PDFJS_ASSETS / "pdf_viewer.js").read_text(encoding="utf-8")

    assert 'docStyle.setProperty("--viewer-container-height"' not in viewer_bundle
    assert 'this.viewer?.style.setProperty("--viewer-container-height"' in viewer_bundle


def test_pdf_resize_paths_avoid_universal_selectors_and_gate_text_layer():
    bridge = PDFJS_SETUP.read_text(encoding="utf-8")
    chat_css = (
        ROOT / "src" / "cyrene" / "workbench" / "webui" / "frontend" / "features" / "chat" / "chat.css"
    ).read_text(encoding="utf-8")
    base_css = (
        ROOT / "src" / "cyrene" / "workbench" / "webui" / "frontend" / "shared" / "theme" / "base.css"
    ).read_text(encoding="utf-8")

    for universal in (
        "body.wbc-resizing-pane-column *",
        "body.wbc-resizing-pane-row *",
        "body.wbc-resizing-side-agent *",
    ):
        assert universal not in chat_css
    assert "data-pdf-resizing" in bridge
    assert "data-pdf-text-idle" in bridge
    assert "data-pdf-page-offscreen" in bridge
    assert "content-visibility: hidden;" in base_css
