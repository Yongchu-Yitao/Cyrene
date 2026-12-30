// Unified portalled right-click context menu for ALL files and URLs across Cyrene.
// Directly reuses Cyrene's shared `.wb-item-context-menu` surface & theme tokens.

import { workbenchServices } from "../runtime/services.jsx"
import { wbSetBrowserOverlayObscured } from "../browser/overlays.jsx"
import { WbcPluginMenuItems } from "../../features/chat/plugin-chat-extensions.jsx"
import { FileMenuIcon } from "./icons.jsx"
import {
  RESOURCE_CONTEXT_MENU_EVENT,
  clampMenuPosition,
  classifyAnchorElement,
  detectContextMenuResourceTarget,
  inferPlatform,
  normalizeFileDescriptor,
  normalizeUrlDescriptor,
  placeSubmenuPosition,
  revealFolderLabelSpec,
} from "./model.mjs"
import {
  copyFilePathAction,
  copyUrlTextAction,
  downloadFileAction,
  listOpenWithAppsAction,
  openFileDefaultAction,
  openUrlDefaultAction,
  openUrlInBuiltInBrowserAction,
  openWithAppAction,
  resolveFileTarget,
  revealFileAction,
} from "./actions.jsx"

var useMenuEffect = React.useEffect;
var useMenuLayoutEffect = React.useLayoutEffect || React.useEffect;
var useMenuRef = React.useRef;
var useMenuState = React.useState;

var THEME_VARS = [
  "--wb-surface", "--wb-card-bg", "--wb-card-bg-strong", "--wb-line", "--wb-line-2",
  "--wb-text", "--wb-muted", "--wb-faint",
  "--wb-control-bg", "--wb-control-hover-bg", "--wb-row-hover-bg",
  "--wb-flyout-bg", "--wb-flyout-border", "--wb-flyout-radius", "--wb-flyout-shadow",
  "--wb-green", "--wb-amber", "--wb-red", "--wb-accent", "--wb-ui-font-scale", "--wb-font",
];

function readMenuPortalTheme() {
  var theme = {};
  var source = document.querySelector(".workbench-shell") || document.documentElement;
  if (!source || typeof getComputedStyle !== "function") return theme;
  var computed = getComputedStyle(source);
  THEME_VARS.forEach(function (name) { theme[name] = computed.getPropertyValue(name); });
  theme.fontFamily = computed.fontFamily;
  return theme;
}

function readDomChatContext(element) {
  var page = element && typeof element.closest === "function" ? element.closest(".wbc-page") : null;
  if (!page) page = document.querySelector(".wbc-page");
  return {
    chatId: String((page && page.getAttribute("data-active-chat-id")) || ""),
    projectId: String((page && page.getAttribute("data-project-id")) || ""),
  };
}

function dispatchResourceMenu(event, detail) {
  if (event && typeof event.preventDefault === "function") event.preventDefault();
  if (event && typeof event.stopPropagation === "function") event.stopPropagation();
  var payload = Object.assign({
    x: event ? Number(event.clientX) || 8 : 8,
    y: event ? Number(event.clientY) || 8 : 8,
    portalTheme: readMenuPortalTheme(),
  }, detail || {});
  window.dispatchEvent(new CustomEvent(RESOURCE_CONTEXT_MENU_EVENT, { detail: payload }));
}

export function openFileContextMenu(event, file, options) {
  var opts = options && typeof options === "object" ? options : {};
  var domCtx = readDomChatContext(event && (event.currentTarget || event.target));
  var descriptor = normalizeFileDescriptor(file, Object.assign({}, opts, {
    chatId: opts.chatId || domCtx.chatId,
    projectId: opts.projectId || domCtx.projectId,
  }));
  dispatchResourceMenu(event, {
    kind: "file",
    descriptor: descriptor,
    onPreview: typeof opts.onPreview === "function" ? opts.onPreview : null,
    previewLabel: opts.previewLabel || "",
    leadingItems: Array.isArray(opts.leadingItems) ? opts.leadingItems : [],
    trailingItems: Array.isArray(opts.trailingItems) ? opts.trailingItems : [],
  });
}

export function openUrlContextMenu(event, target, options) {
  var opts = options && typeof options === "object" ? options : {};
  var domCtx = readDomChatContext(event && (event.currentTarget || event.target));
  var descriptor = normalizeUrlDescriptor(target, Object.assign({}, opts, {
    chatId: opts.chatId || domCtx.chatId,
    projectId: opts.projectId || domCtx.projectId,
  }));
  if (!descriptor.url) return;
  dispatchResourceMenu(event, {
    kind: "url",
    descriptor: descriptor,
    onOpenBuiltIn: typeof opts.onOpenBuiltIn === "function" ? opts.onOpenBuiltIn : null,
    builtInLabel: opts.builtInLabel || "",
    leadingItems: Array.isArray(opts.leadingItems) ? opts.leadingItems : [],
    trailingItems: Array.isArray(opts.trailingItems) ? opts.trailingItems : [],
  });
}

export function fileContextMenuProps(file, options) {
  if (!file) return {};
  return {
    "data-cyrene-context-menu": "true",
    onContextMenu: function (event) { openFileContextMenu(event, file, options); },
  };
}

export function urlContextMenuProps(target, options) {
  if (!target) return {};
  return {
    "data-cyrene-context-menu": "true",
    onContextMenu: function (event) { openUrlContextMenu(event, target, options); },
  };
}

function CustomMenuGroup({ items, position, onClose }) {
  var valid = (Array.isArray(items) ? items : []).filter(Boolean);
  if (!valid.length) return null;
  var buttons = valid.map(function (item, idx) {
    if (item.separator) return <div key={"sep-" + idx} className="wb-item-context-separator" role="separator" />;
    return (
      <button
        key={item.id || ("custom-" + idx)}
        type="button"
        role="menuitem"
        className={item.danger ? "danger" : undefined}
        disabled={!!item.disabled}
        onClick={function () { onClose(); if (typeof item.onSelect === "function") item.onSelect(); }}
      >
        {item.icon ? <FileMenuIcon name={item.icon} /> : null}
        <span className="wb-file-context-label">{item.label}</span>
      </button>
    );
  });
  return position === "leading"
    ? <>{buttons}<div className="wb-item-context-separator" role="separator" /></>
    : <><div className="wb-item-context-separator" role="separator" />{buttons}</>;
}

function MenuActionRow({ icon, label, onHover, onClick }) {
  return (
    <button type="button" role="menuitem" onMouseEnter={onHover} onClick={onClick}>
      <FileMenuIcon name={icon} />
      <span className="wb-file-context-label">{label}</span>
    </button>
  );
}

function OpenWithTriggerRow({ openWithRef, nativeDialog, submenuOpen, onOpenSubmenu, onScheduleClose, onNativeClick, t }) {
  return (
    <button
      ref={openWithRef}
      type="button"
      role="menuitem"
      aria-haspopup={nativeDialog ? undefined : "menu"}
      aria-expanded={nativeDialog ? undefined : submenuOpen}
      className={submenuOpen ? "is-submenu-open" : undefined}
      onMouseEnter={function () { if (!nativeDialog) onOpenSubmenu(); }}
      onMouseLeave={onScheduleClose}
      onClick={function () { if (nativeDialog) onNativeClick(); else onOpenSubmenu(); }}
    >
      <FileMenuIcon name="openWith" />
      <span className="wb-file-context-label">{t("fileMenu.openWith", "Open With")}</span>
      {!nativeDialog ? <span className="wb-file-context-chevron"><FileMenuIcon name="chevronRight" /></span> : null}
    </button>
  );
}

function OpenWithSubmenu({ submenuRef, submenuState, pos, portalTheme, onPickApp, onChooseOther, onMouseEnter, onMouseLeave, t }) {
  var apps = Array.isArray(submenuState.apps) ? submenuState.apps : [];
  var canChoose = submenuState.canChooseApp !== false && Boolean(window.cyrene && window.cyrene.openWith);
  return (
    <div
      ref={submenuRef}
      className="wb-item-context-menu wb-file-context-submenu"
      role="menu"
      aria-label={t("fileMenu.openWith", "Open With")}
      style={Object.assign({}, portalTheme, { left: pos.left + "px", top: pos.top + "px" })}
      onMouseEnter={onMouseEnter}
      onMouseLeave={onMouseLeave}
      onContextMenu={function (event) { event.preventDefault(); }}
    >
      {submenuState.loading ? (
        <div className="wb-file-context-status" role="status">{t("fileMenu.loadingApps", "Loading apps…")}</div>
      ) : apps.length ? (
        apps.map(function (appItem) {
          return (
            <button key={appItem.path} type="button" role="menuitem" onClick={function () { onPickApp(appItem.path); }}>
              {appItem.icon
                ? <img className="wb-file-context-app-icon" src={appItem.icon} alt="" draggable="false" />
                : <FileMenuIcon name="app" />}
              <span className="wb-file-context-label">{appItem.name}</span>
              {appItem.isDefault ? <span className="wb-file-context-tag">{t("fileMenu.defaultApp", "Default")}</span> : null}
            </button>
          );
        })
      ) : (
        <div className="wb-file-context-status">{t("fileMenu.noAppsFound", "No registered applications found")}</div>
      )}
      {canChoose ? (
        <>
          <div className="wb-item-context-separator" role="separator" />
          <button type="button" role="menuitem" onClick={onChooseOther}>
            <FileMenuIcon name="openWith" />
            <span className="wb-file-context-label">{t("fileMenu.chooseApplication", "Other application…")}</span>
          </button>
        </>
      ) : null}
    </div>
  );
}

function resolveFileBodyMeta(menu, resolved, t) {
  var file = menu.descriptor;
  var isDir = Boolean(file.isDirectory || (resolved && resolved.isDirectory));
  var platform = inferPlatform((resolved && resolved.platform) || (window.cyrene && window.cyrene.platform), navigator);
  var revealSpec = revealFolderLabelSpec(platform);
  return {
    file: file,
    isDir: isDir,
    revealLabel: t(revealSpec.key, revealSpec.fallback),
    previewLabel: menu.previewLabel || (isDir ? t("fileMenu.openFolderInApp", "Open folder") : t("fileMenu.preview", "Preview")),
    previewIcon: isDir ? "folder" : "preview",
  };
}

function FileMenuBody({ menu, resolved, appsState, submenuOpen, openWithRef, onOpenSubmenu, onScheduleClose, onClose, t }) {
  var meta = resolveFileBodyMeta(menu, resolved, t);
  var file = meta.file;
  var nativeDialog = Boolean(appsState && appsState.nativeDialog);

  return (
    <>
      <CustomMenuGroup items={menu.leadingItems} position="leading" onClose={onClose} />
      {menu.onPreview ? <MenuActionRow icon={meta.previewIcon} label={meta.previewLabel} onHover={onScheduleClose} onClick={function () { onClose(); menu.onPreview(); }} /> : null}
      <MenuActionRow icon="open" label={t("fileMenu.open", "Open")} onHover={onScheduleClose} onClick={function () { onClose(); openFileDefaultAction(file, resolved, t); }} />
      {!meta.isDir ? (
        <OpenWithTriggerRow
          openWithRef={openWithRef}
          nativeDialog={nativeDialog}
          submenuOpen={submenuOpen}
          onOpenSubmenu={onOpenSubmenu}
          onScheduleClose={onScheduleClose}
          onNativeClick={function () { onClose(); openWithAppAction("file", file, resolved, "", { choose: "native" }, t); }}
          t={t}
        />
      ) : null}
      <div className="wb-item-context-separator" role="separator" />
      <MenuActionRow icon="folder" label={meta.revealLabel} onHover={onScheduleClose} onClick={function () { onClose(); revealFileAction(file, resolved, t); }} />
      {!meta.isDir ? <MenuActionRow icon="download" label={t("fileMenu.download", "Download")} onHover={onScheduleClose} onClick={function () { onClose(); downloadFileAction(file, resolved, t); }} /> : null}
      <MenuActionRow icon="copy" label={t("fileMenu.copyPath", "Copy Path")} onHover={onScheduleClose} onClick={function () { onClose(); copyFilePathAction(file, resolved, t); }} />
      <WbcPluginMenuItems location="file_context_menu" context={file} onClose={onClose} className="wb-file-context-plugin-row" />
      <CustomMenuGroup items={menu.trailingItems} position="trailing" onClose={onClose} />
    </>
  );
}

function resolveUrlBodyMeta(menu, appsState, t) {
  var target = menu.descriptor;
  var isHttp = /^https?:\/\//i.test(target.url);
  var hasBridge = Boolean(target.chatId && window.cyrene && window.cyrene.browser && window.cyrene.browser.createTab);
  var hasApps = Boolean(appsState && (appsState.loading || (appsState.apps && appsState.apps.length)));
  return {
    target: target,
    canOpenBuiltIn: isHttp && Boolean(menu.onOpenBuiltIn || hasBridge),
    showOpenWith: isHttp && Boolean((window.cyrene && window.cyrene.openWith) || hasApps),
    builtInLabel: menu.builtInLabel || t("urlMenu.openInBuiltInBrowser", "Open in built-in browser"),
  };
}

function UrlMenuBody({ menu, appsState, submenuOpen, openWithRef, onOpenSubmenu, onScheduleClose, onClose, t }) {
  var meta = resolveUrlBodyMeta(menu, appsState, t);
  var target = meta.target;

  return (
    <>
      <CustomMenuGroup items={menu.leadingItems} position="leading" onClose={onClose} />
      <MenuActionRow icon="open" label={t("urlMenu.open", "Open")} onHover={onScheduleClose} onClick={function () { onClose(); openUrlDefaultAction(target, t); }} />
      {meta.showOpenWith ? (
        <OpenWithTriggerRow
          openWithRef={openWithRef}
          nativeDialog={false}
          submenuOpen={submenuOpen}
          onOpenSubmenu={onOpenSubmenu}
          onScheduleClose={onScheduleClose}
          onNativeClick={onOpenSubmenu}
          t={t}
        />
      ) : null}
      {meta.canOpenBuiltIn ? (
        <MenuActionRow
          icon="browser"
          label={meta.builtInLabel}
          onHover={onScheduleClose}
          onClick={function () { onClose(); openUrlInBuiltInBrowserAction(target, menu.onOpenBuiltIn, t); }}
        />
      ) : null}
      <div className="wb-item-context-separator" role="separator" />
      <MenuActionRow icon="link" label={t("urlMenu.copyLink", "Copy Link")} onHover={onScheduleClose} onClick={function () { onClose(); copyUrlTextAction(target.url, "urlMenu.linkCopied", "Link copied", t); }} />
      {target.text ? <MenuActionRow icon="text" label={t("urlMenu.copyText", "Copy Link Text")} onHover={onScheduleClose} onClick={function () { onClose(); copyUrlTextAction(target.text, "urlMenu.textCopied", "Link text copied", t); }} /> : null}
      <WbcPluginMenuItems location="url_context_menu" context={target} onClose={onClose} className="wb-file-context-plugin-row" />
      <CustomMenuGroup items={menu.trailingItems} position="trailing" onClose={onClose} />
    </>
  );
}

function moveMenuFocus(menuNode, key) {
  if (!menuNode) return;
  var items = Array.prototype.slice.call(menuNode.querySelectorAll("[role='menuitem']:not(:disabled)"));
  if (!items.length) return;
  var current = items.indexOf(document.activeElement);
  var last = items.length - 1;
  var next = key === "Home" ? 0
    : key === "End" ? last
    : key === "ArrowUp" ? (current <= 0 ? last : current - 1)
    : (current < 0 || current >= last ? 0 : current + 1);
  items[next].focus();
}

function handleContextMenuKeydown(event, menuNode, submenuOpen, onOpenSubmenu, onCloseSubmenu, onClose) {
  if (event.key === "Escape") { event.preventDefault(); if (submenuOpen) onCloseSubmenu(); else onClose(); return; }
  if (event.key === "ArrowLeft" && submenuOpen) { event.preventDefault(); onCloseSubmenu(); return; }
  if (event.key === "ArrowRight" && document.activeElement && document.activeElement.getAttribute("aria-haspopup") === "menu") {
    event.preventDefault();
    onOpenSubmenu();
    return;
  }
  if (["ArrowDown", "ArrowUp", "Home", "End"].indexOf(event.key) >= 0) {
    event.preventDefault();
    moveMenuFocus(menuNode, event.key);
  }
}

var EMPTY_APPS = { loading: false, apps: [], canChooseApp: false, nativeDialog: false };

function useMenuAsyncPrefetch(menu) {
  var [state, setState] = useMenuState({ resolved: null, apps: EMPTY_APPS });
  useMenuEffect(function () {
    if (!menu) { setState({ resolved: null, apps: EMPTY_APPS }); return undefined; }
    var cancelled = false;
    setState({ resolved: null, apps: Object.assign({}, EMPTY_APPS, { loading: true }) });
    (async function () {
      var resolved = menu.kind === "file" ? await resolveFileTarget(menu.descriptor) : null;
      if (cancelled) return;
      if (resolved) setState(function (prev) { return { resolved: resolved, apps: prev.apps }; });
      if (menu.kind === "file" && (menu.descriptor.isDirectory || (resolved && resolved.isDirectory))) {
        setState({ resolved: resolved, apps: EMPTY_APPS });
        return;
      }
      var appsResult = await listOpenWithAppsAction(menu.kind, menu.descriptor, resolved);
      if (!cancelled) setState({ resolved: resolved, apps: Object.assign({}, EMPTY_APPS, appsResult || {}) });
    })();
    return function () { cancelled = true; };
  }, [menu]);
  return state;
}

function useMenuLifecycle(menu, menuRef, submenuOpen, openSubmenu, closeSubmenuNow, onClose) {
  useMenuEffect(function () {
    if (!menu) return undefined;
    wbSetBrowserOverlayObscured(1);
    function onKey(event) { handleContextMenuKeydown(event, menuRef.current, submenuOpen, openSubmenu, closeSubmenuNow, onClose); }
    function onScroll(event) {
      var target = event && event.target;
      if (target && target.nodeType === 1 && target.closest && target.closest(".wb-file-context-layer")) return;
      onClose();
    }
    window.addEventListener("resize", onClose);
    window.addEventListener("scroll", onScroll, true);
    document.addEventListener("keydown", onKey);
    return function () {
      wbSetBrowserOverlayObscured(-1);
      window.removeEventListener("resize", onClose);
      window.removeEventListener("scroll", onScroll, true);
      document.removeEventListener("keydown", onKey);
    };
  }, [!!menu, submenuOpen]);
}

function WorkbenchFileContextMenu({ menu, onClose, t }) {
  var menuRef = useMenuRef(null);
  var openWithRef = useMenuRef(null);
  var submenuRef = useMenuRef(null);
  var closeTimerRef = useMenuRef(0);
  var prefetched = useMenuAsyncPrefetch(menu);
  var [pos, setPos] = useMenuState({ left: 8, top: 8 });
  var [submenu, setSubmenu] = useMenuState({ open: false, left: 0, top: 0 });

  function cancelClose() { if (closeTimerRef.current) { clearTimeout(closeTimerRef.current); closeTimerRef.current = 0; } }
  function closeSubmenuNow() { cancelClose(); setSubmenu(function (prev) { return prev.open ? Object.assign({}, prev, { open: false }) : prev; }); }
  function scheduleClose() { cancelClose(); closeTimerRef.current = setTimeout(closeSubmenuNow, 150); }
  function openSubmenu() {
    cancelClose();
    var rect = openWithRef.current ? openWithRef.current.getBoundingClientRect() : null;
    var count = Array.isArray(prefetched.apps.apps) ? prefetched.apps.apps.length : 0;
    var nextPos = placeSubmenuPosition(rect, 236, Math.min(320, Math.max(88, count * 34 + 62)), window.innerWidth, window.innerHeight);
    setSubmenu({ open: true, left: nextPos.left, top: nextPos.top });
  }

  useMenuLayoutEffect(function () {
    if (!menu) return;
    var node = menuRef.current;
    setPos(clampMenuPosition(menu.x, menu.y, node ? node.offsetWidth : 228, node ? node.offsetHeight : 230, window.innerWidth, window.innerHeight));
    setSubmenu({ open: false, left: 0, top: 0 });
  }, [menu]);
  useMenuLayoutEffect(function () {
    if (!submenu.open || !submenuRef.current || !openWithRef.current) return;
    var rect = openWithRef.current.getBoundingClientRect();
    var nextPos = placeSubmenuPosition(rect, submenuRef.current.offsetWidth, submenuRef.current.offsetHeight, window.innerWidth, window.innerHeight);
    setSubmenu(function (prev) {
      return prev.open && prev.left === nextPos.left && prev.top === nextPos.top ? prev : { open: true, left: nextPos.left, top: nextPos.top };
    });
  }, [submenu.open, prefetched.apps]);
  useMenuLifecycle(menu, menuRef, submenu.open, openSubmenu, closeSubmenuNow, onClose);
  useMenuEffect(function () { return cancelClose; }, []);

  if (!menu || typeof ReactDOM === "undefined") return null;
  var portalTheme = menu.portalTheme || readMenuPortalTheme();
  var label = menu.kind === "url" ? (menu.descriptor.title || menu.descriptor.url) : (menu.descriptor.name || "file");

  return ReactDOM.createPortal((
    <div className="wb-item-context-layer wb-file-context-layer" style={portalTheme} data-cyrene-context-menu="true">
      <div className="wb-item-context-scrim" onPointerDown={onClose} onContextMenu={function (e) { e.preventDefault(); onClose(); }} />
      <div ref={menuRef} className="wb-item-context-menu wb-file-context-menu" role="menu" aria-label={label}
        style={Object.assign({}, portalTheme, { left: pos.left + "px", top: pos.top + "px" })}
        onContextMenu={function (e) { e.preventDefault(); }}>
        {menu.kind === "url" ? (
          <UrlMenuBody menu={menu} appsState={prefetched.apps} submenuOpen={submenu.open} openWithRef={openWithRef}
            onOpenSubmenu={openSubmenu} onScheduleClose={scheduleClose} onClose={onClose} t={t} />
        ) : (
          <FileMenuBody menu={menu} resolved={prefetched.resolved} appsState={prefetched.apps} submenuOpen={submenu.open}
            openWithRef={openWithRef} onOpenSubmenu={openSubmenu} onScheduleClose={scheduleClose} onClose={onClose} t={t} />
        )}
      </div>
      {submenu.open ? (
        <OpenWithSubmenu submenuRef={submenuRef} submenuState={prefetched.apps} pos={submenu} portalTheme={portalTheme}
          onMouseEnter={cancelClose} onMouseLeave={scheduleClose} t={t}
          onPickApp={function (appPath) { onClose(); openWithAppAction(menu.kind, menu.descriptor, prefetched.resolved, appPath, {}, t); }}
          onChooseOther={function () { onClose(); openWithAppAction(menu.kind, menu.descriptor, prefetched.resolved, "", { choose: "picker" }, t); }} />
      ) : null}
    </div>
  ), document.body);
}

export function WorkbenchFileContextMenuHost() {
  var i18n = workbenchServices.i18n().use();
  var t = i18n && typeof i18n.t === "function" ? i18n.t : function (_k, fb) { return fb; };
  var [menu, setMenu] = useMenuState(null);

  useMenuEffect(function () {
    function onOpen(event) {
      var detail = event && event.detail;
      if (detail && detail.descriptor) setMenu(detail);
    }
    function onAnchorContextMenu(event) {
      if (!event || event.defaultPrevented) return;
      var classified = detectContextMenuResourceTarget(event, window.location.origin);
      if (!classified) return;
      if (classified.kind === "file") openFileContextMenu(event, classified.descriptor);
      else openUrlContextMenu(event, classified.descriptor);
    }
    window.addEventListener(RESOURCE_CONTEXT_MENU_EVENT, onOpen);
    document.addEventListener("contextmenu", onAnchorContextMenu);
    return function () {
      window.removeEventListener(RESOURCE_CONTEXT_MENU_EVENT, onOpen);
      document.removeEventListener("contextmenu", onAnchorContextMenu);
    };
  }, []);

  return <WorkbenchFileContextMenu menu={menu} onClose={function () { setMenu(null); }} t={t} />;
}
