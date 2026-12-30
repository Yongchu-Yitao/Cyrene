from pathlib import Path

from conftest import workbench_i18n_source, workbench_shell_source, workbench_style_source


ROOT = Path(__file__).resolve().parents[1]


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_electron_publishes_cross_session_browser_manager_state():
    main = read("electron/main.js") + "\n" + read("electron/browser/browser-sessions.js")
    preload = read("electron/preload.js")

    assert "browserManagerState()" in main
    assert "for (const manager of this.browserTabManagers.values())" in main
    assert "pageCount: pages.length" in main
    assert "browser:manager-state" in main
    assert "browser:get-manager-state" in main
    assert "getManagerState: () => ipcRenderer.invoke('browser:get-manager-state')" in preload
    assert "browser:control-download" in main
    assert "controlDownload: (info) => ipcRenderer.invoke('browser:control-download', info || {})" in preload
    assert "onManagerState: (callback)" in preload


def test_downloads_are_associated_with_the_originating_browser_page():
    main = read("electron/main.js") + "\n" + read("electron/browser/browser-sessions.js")

    assert "browserSession.on('will-download'" in main
    assert "browserContentOwners.set(view.webContents, { sessionId: this.sessionId, tabId: id })" in main
    assert "downloads: byPage.get(key) || []" in main
    assert "item.on('updated'" in main
    assert "item.once('done'" in main
    assert "downloads," in main


def test_global_download_center_supports_pause_resume_cancel_and_progress():
    main = read("electron/main.js") + "\n" + read("electron/browser/browser-sessions.js")
    source = workbench_shell_source()
    styles = workbench_style_source()

    assert "controlBrowserDownload(downloadId, action)" in main
    assert "record.item.pause()" in main
    assert "record.item.resume()" in main
    assert "record.item.cancel()" in main
    assert 'className="workbench-browser-manager-download-center"' in source
    assert 'className="workbench-browser-manager-download-list"' in source
    assert 'controlManagedBrowserDownload(download, download.paused ? "resume" : "pause", event)' in source
    assert 'controlManagedBrowserDownload(download, "cancel", event)' in source
    assert 'role="progressbar"' in source
    assert source.index('className="workbench-browser-manager-list"') < source.index('className="workbench-browser-manager-download-center"')
    assert ".workbench-browser-manager-download-center {" in styles
    assert "border-top:" in styles.split(".workbench-browser-manager-download-center {", 1)[1].split("}", 1)[0]
    assert "scrollbar-width: none" in styles.split(".workbench-browser-manager-list {", 1)[1].split("}", 1)[0]
    assert "scrollbar-width: none" in styles.split(".workbench-browser-manager-download-list {", 1)[1].split("}", 1)[0]
    assert ".workbench-browser-manager-download-list::-webkit-scrollbar" in styles


def test_topbar_manager_keeps_the_existing_pinned_resource_hint():
    source = workbench_shell_source()
    styles = workbench_style_source()

    assert 'workbench-browser-manager-button' in source
    assert 'className="workbench-browser-manager-download-center"' in source
    assert 'workbench-island-browser-sat workbench-browser-manager-anchor' in source
    assert 'workbench-island-inline-pin' in source
    assert 'workbench-island-pin-sat' in source
    assert ".workbench-browser-manager-menu {" in styles
    assert ".workbench-island-browser-sat" in styles
    assert ".workbench-island-satellite" in styles
    assert source.index("<WorkbenchDropletSatellite") < source.index("<WorkbenchBrowserDropletSatellite")


def test_browser_manager_entry_hides_when_there_are_no_pages_or_downloads():
    source = workbench_shell_source()

    assert "active: !!(browserManagerPages.length || browserManagerDownloads.length)" in source
    assert "var browserSplit = hasBrowser && !!browserManager.active;" in source
    assert "aria-hidden={!p.browserSplit}" in source
    assert "if (browserManagerMenu && !browserManagerState.pageCount && !browserManagerState.downloadCount)" in source


def test_browser_manager_topbar_uses_page_favicons_and_opaque_flyout():
    source = workbench_shell_source()
    styles = workbench_style_source()

    assert "browserManagerPreviewPages" in source
    assert 'className="workbench-browser-manager-preview"' in source
    assert "page.favicon ? <img" in source
    assert 'className="workbench-browser-manager-count"' not in source
    for token in ("--wb-flyout-bg", "--wb-flyout-border", "--wb-flyout-radius", "--wb-flyout-shadow"):
        assert f'"{token}"' in source
    assert "background: var(--wb-flyout-bg, var(--wb-card-bg-strong, var(--wb-card-bg, #ffffff)));" in styles
    assert ".workbench-browser-manager-preview-icon img {" in styles
    assert "border-color: color-mix(in srgb, var(--wb-blue) 34%, var(--wb-line));" in styles
    manager_button = styles.split(".workbench-browser-manager-button {", 1)[1].split("}", 1)[0]
    preview_icon = styles.split(".workbench-browser-manager-preview-icon {", 1)[1].split("}", 1)[0]
    assert "height: 32px" in manager_button
    assert "border-radius: 999px" in manager_button
    assert "width: 20px" in preview_icon
    assert "border-radius: 999px" in preview_icon


def test_browser_manager_can_pin_pages_and_pinned_browser_keeps_its_favicon():
    source = read("src/cyrene/workbench/webui/frontend/features/shell/topbar.jsx")
    island_source = read("src/cyrene/workbench/webui/frontend/features/shell/topbar-island.jsx")
    styles = workbench_style_source()

    assert "function toggleManagedBrowserPin(page, event)" in source
    assert "var pinnedResource = pinnedBrowserResource(page);" in source
    assert 'stableRef: String(page.sessionId || "")' in source
    assert 'favicon: String(page.favicon || "")' in source
    assert 'name={pinnedResource ? "pinned-off" : "pin"}' in source
    assert '<><WorkbenchAssetIcon name="browser" />{resource.favicon ? <img' in island_source
    assert "function browserOwnerSession(page)" in source
    assert "String(page && page.sessionId || \"\")" in source
    assert "bridge.activateTab({ sessionId: page.sessionId, tabId: page.tabId })" in source
    assert "grid-template-columns: minmax(max-content, 1fr) minmax(0, auto) minmax(max-content, 1fr);" in styles


def test_browser_manager_uses_packaged_tabler_icon_assets_and_i18n():
    build = read("src/cyrene/workbench/webui/build-jsx.mjs")
    source = workbench_shell_source()
    translations = workbench_i18n_source()

    for icon in ("browser.svg", "chevron-down.svg", "devices.svg", "download.svg", "reload.svg", "volume.svg", "volume-off.svg", "pin.svg", "pinned-off.svg", "player-pause.svg", "player-play.svg", "x.svg"):
        assert f"'{icon}'" in build
    assert 'name="devices"' in source
    assert '"workbench.browserManager.title": "Browser pages"' in translations
    assert '"workbench.browserManager.title": "浏览器页面"' in translations
