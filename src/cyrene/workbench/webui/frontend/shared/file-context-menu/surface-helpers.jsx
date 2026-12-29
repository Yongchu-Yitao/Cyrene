// Concise one-line adapters for integrating the unified File & URL context menu
// into existing workbench surfaces without adding branching complexity to callers.

import { openFileContextMenu, openUrlContextMenu } from "./index.jsx"
import { copyUrlTextAction, openUrlDefaultAction } from "./actions.jsx"
import { FileMenuIcon } from "./icons.jsx"

export function fileSurfaceContextProps(file, options) {
  if (!file) return {};
  return {
    "data-cyrene-context-menu": "true",
    onContextMenu: function (event) { openFileContextMenu(event, file, options); },
  };
}

export function pathSurfaceContextProps(path, options) {
  var raw = String(path || "").trim();
  if (!raw) return {};
  var opts = options && typeof options === "object" ? options : {};
  var name = opts.name || raw.split(/[\\/]/).pop() || "file";
  return fileSurfaceContextProps({ path: raw, name: name, chatId: opts.chatId, projectId: opts.projectId, source: opts.source }, opts);
}

export function urlSurfaceContextProps(url, options) {
  var raw = String(url || "").trim();
  if (!raw) return {};
  return {
    "data-cyrene-context-menu": "true",
    onContextMenu: function (event) { openUrlContextMenu(event, Object.assign({ url: raw }, options || {}), options); },
  };
}

export function openTopbarPinnedMenu(event, resource, handlers) {
  var t = handlers.t;
  var unpinItem = handlers.onUnpinResource ? [{
    id: "unpin-resource",
    label: t("workbench.resourceShelf.remove", "Remove from topbar"),
    icon: "x",
    danger: true,
    onSelect: function () { handlers.onUnpinResource(resource); },
  }] : [];
  if (resource && resource.kind === "file") {
    handlers.closeMenus();
    var fileObj = resource.file && Object.keys(resource.file).length ? resource.file : resource;
    openFileContextMenu(event, fileObj, {
      chatId: resource.ownerSessionId,
      projectId: resource.ownerProjectId,
      onPreview: handlers.onOpenPinnedResource ? function () { handlers.onOpenPinnedResource(resource); } : null,
      previewLabel: t("workbench.resourceShelf.openFile", "Open file"),
      trailingItems: unpinItem,
    });
    return true;
  }
  if (resource && resource.kind === "browser" && resource.url) {
    handlers.closeMenus();
    openUrlContextMenu(event, { url: resource.url, title: resource.title, chatId: resource.ownerSessionId, tabId: resource.tabId }, {
      chatId: resource.ownerSessionId,
      onOpenBuiltIn: handlers.onOpenPinnedResource ? function () { handlers.onOpenPinnedResource(resource); } : null,
      builtInLabel: t("workbench.resourceShelf.openBrowser", "Open owner conversation"),
      trailingItems: unpinItem,
    });
    return true;
  }
  return false;
}

export function openTopbarFileTabMenu(event, item, handlers) {
  if (!item || item.kind !== "file" || !item.payload) return false;
  var t = handlers.t;
  handlers.closeMenus();
  var trailing = [];
  if (handlers.onTogglePinnedSession) {
    trailing.push({
      id: "pin-file-tab",
      label: item.pinned ? t("workbench.sessionMenu.unpin", "Unpin tab") : t("workbench.sessionMenu.pin", "Pin tab"),
      onSelect: function () { handlers.onTogglePinnedSession(item); },
    });
  }
  if (handlers.onRemoveSessionTab) {
    trailing.push({
      id: "remove-file-tab",
      label: t("workbench.sessionMenu.remove", "Remove"),
      icon: "x",
      danger: true,
      onSelect: function () { handlers.onRemoveSessionTab(item); },
    });
  }
  openFileContextMenu(event, item.payload, {
    chatId: item.ownerChatId,
    projectId: item.projectId,
    onPreview: handlers.onOpenSession ? function () { handlers.onOpenSession(item); } : null,
    previewLabel: t("workbench.resourceShelf.openFile", "Open file"),
    trailingItems: trailing,
  });
  return true;
}

export function openLibraryItemResourceMenu(event, ctx) {
  var item = ctx.item;
  var L = ctx.L;
  var leading = [{ id: "details", label: L("library.openDetails", "Open details"), icon: "panel", onSelect: function () { ctx.select(item.id); } }];
  if (!ctx.isTrash) {
    leading.push({ id: "star", label: item.starred ? L("library.removeStar", "Remove star") : L("library.addStar", "Add star"), icon: "star", onSelect: function () { ctx.toggleStar(item); } });
  }
  var trailing = ctx.isTrash
    ? [
      { id: "restore", label: L("library.restore", "Restore"), icon: "restore", onSelect: function () { ctx.restore(item); } },
      { id: "perm-delete", label: L("library.permanentDelete", "Delete permanently"), icon: "trash", danger: true, onSelect: function () { ctx.permanentlyDeleteItem(item); } },
    ]
    : [{ id: "trash", label: L("library.moveToTrash", "Move to trash"), icon: "trash", danger: true, onSelect: function () { ctx.removeItem(item); } }];

  if (Number(item && item.attachment_count || 0) > 0 && ctx.rawUrl) {
    openFileContextMenu(event, {
      name: ctx.title,
      url: ctx.rawUrl,
      sourceKind: "library",
      libraryItemId: item.id,
      projectId: ctx.workspace,
    }, { projectId: ctx.workspace, sourceKind: "library", libraryItemId: item.id, leadingItems: leading, trailingItems: trailing });
    return true;
  }
  var itemUrl = String(item && item.url || "").trim();
  if (/^https?:\/\//i.test(itemUrl)) {
    openUrlContextMenu(event, { url: itemUrl, title: ctx.title }, { leadingItems: leading, trailingItems: trailing });
    return true;
  }
  return false;
}

export function BrowserTabUrlMenuItems({ tab, closeMenu, label }) {
  var url = String(tab && tab.url || "").trim();
  if (!/^https?:\/\//i.test(url)) return null;
  return (
    <>
      <div className="wb-item-context-separator" />
      <button type="button" role="menuitem" onClick={function () { closeMenu(); openUrlDefaultAction({ url: url }, label); }}>
        <FileMenuIcon name="open" />{label("urlMenu.open", "Open")}
      </button>
      <button type="button" role="menuitem" onClick={function () { closeMenu(); copyUrlTextAction(url, "urlMenu.linkCopied", "Link copied", label); }}>
        <FileMenuIcon name="link" />{label("urlMenu.copyLink", "Copy Link")}
      </button>
    </>
  );
}

export function changeSplitPickerProps(change) {
  return pathSurfaceContextProps(change && change.path, { chatId: change && change.chatId, source: "change" });
}

export function changeSplitItemProps(change, item, setPickerOpen, onSelect) {
  return pathSurfaceContextProps(item && item.path, {
    chatId: change && change.chatId,
    source: "change",
    onPreview: onSelect ? function () {
      setPickerOpen(false);
      onSelect(Object.assign({}, change, { path: item.path, file: item }));
    } : null,
  });
}

export function topbarSessionBrowserProps(browserRes, item, closeSessionMenu, onOpenSessionResource) {
  if (!browserRes || !browserRes.url) return {};
  return {
    "data-cyrene-context-menu": "true",
    onContextMenu: function (event) {
      closeSessionMenu();
      openUrlContextMenu(event, { url: browserRes.url, title: browserRes.title, chatId: item && item.id }, {
        chatId: item && item.id,
        onOpenBuiltIn: onOpenSessionResource ? function () { onOpenSessionResource(item, { type: "browser" }); } : null,
      });
    },
  };
}

export function topbarSessionFileProps(file, item, closeSessionMenu, onOpenSessionResource) {
  if (!file) return {};
  return {
    "data-cyrene-context-menu": "true",
    onContextMenu: function (event) {
      closeSessionMenu();
      openFileContextMenu(event, file, {
        chatId: item && item.id,
        projectId: item && item.projectId,
        onPreview: onOpenSessionResource ? function () { onOpenSessionResource(item, { type: "file", file: file }); } : null,
      });
    },
  };
}

export function topbarManagerPageProps(page, pageTitle, closeMenu, openManagedBrowserPage) {
  if (!page || !page.url) return {};
  return {
    "data-cyrene-context-menu": "true",
    onContextMenu: function (event) {
      closeMenu();
      openUrlContextMenu(event, { url: page.url, title: pageTitle, chatId: page.sessionId, tabId: page.tabId }, {
        chatId: page.sessionId,
        onOpenBuiltIn: !page.closed ? function () { openManagedBrowserPage(page); } : null,
      });
    },
  };
}

export function libraryInfoFileMenuProps(item, attachment, rawUrl, title) {
  return fileSurfaceContextProps({
    name: (attachment && (attachment.filename || attachment.name)) || title,
    path: (attachment && attachment.path) || "",
    url: rawUrl,
    sourceKind: "library",
    libraryItemId: item && item.id,
  });
}
