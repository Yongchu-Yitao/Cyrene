// Action executors for Cyrene's shared File & URL right-click context menu.
// Prefers Electron's native desktop bridge and falls back cleanly to local
// backend endpoints / browser APIs in web mode.

import { workbenchServices } from "../runtime/services.jsx"
import { buildFallbackDownloadUrl, fallbackCopyPath } from "./model.mjs"

function toast(message, type) {
  var fb = workbenchServices.feedback();
  if (fb && typeof fb.showToast === "function" && message) {
    fb.showToast(String(message), type || "info");
  }
}

function errorMessage(err, fallback) {
  return String((err && err.message) || err || fallback);
}

async function postJson(url, body) {
  var response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  var payload = {};
  try { payload = await response.json(); } catch (_) {}
  if (!response.ok || (payload && payload.ok === false && payload.error)) {
    throw new Error(String((payload && (payload.error || payload.message)) || ("HTTP " + response.status)));
  }
  return payload || {};
}

export async function resolveFileTarget(descriptor) {
  if (!descriptor) return { ok: false, exists: false, path: "", downloadUrl: "" };
  try {
    var response = await fetch("/api/workbench/files/resolve", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(descriptor),
    });
    var payload = await response.json();
    if (payload && typeof payload === "object") return payload;
  } catch (_) {}
  return { ok: false, exists: false, path: "", downloadUrl: "" };
}

async function ensureResolvedFile(descriptor, cachedResolved) {
  if (cachedResolved && (cachedResolved.ok || cachedResolved.path)) return cachedResolved;
  return resolveFileTarget(descriptor);
}

export async function copyTextToClipboard(text) {
  var value = String(text || "");
  if (!value) throw new Error("empty");
  var desktop = window.cyrene;
  if (desktop && typeof desktop.writeClipboardText === "function") {
    await desktop.writeClipboardText(value);
    return;
  }
  if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
    await navigator.clipboard.writeText(value);
    return;
  }
  var area = document.createElement("textarea");
  area.value = value;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.appendChild(area);
  area.select();
  var copied = document.execCommand("copy");
  document.body.removeChild(area);
  if (!copied) throw new Error("copy_failed");
}

export async function copyFilePathAction(descriptor, cachedResolved, t) {
  var resolved = await ensureResolvedFile(descriptor, cachedResolved);
  var text = String((resolved && (resolved.path || resolved.displayPath)) || fallbackCopyPath(descriptor) || "").trim();
  if (!text) {
    toast(t("fileMenu.pathUnavailable", "File path is unavailable."), "error");
    return;
  }
  try {
    await copyTextToClipboard(text);
    toast(t("fileMenu.pathCopied", "Path copied"), "success");
  } catch (_) {
    toast(t("fileMenu.copyFailed", "Failed to copy to clipboard."), "error");
  }
}

export async function copyUrlTextAction(value, successKey, successFallback, t) {
  var text = String(value || "").trim();
  if (!text) return;
  try {
    await copyTextToClipboard(text);
    toast(t(successKey, successFallback), "success");
  } catch (_) {
    toast(t("fileMenu.copyFailed", "Failed to copy to clipboard."), "error");
  }
}

export async function downloadFileAction(descriptor, cachedResolved, t) {
  if (!descriptor || descriptor.isDirectory) return;
  var resolved = await ensureResolvedFile(descriptor, cachedResolved);
  var url = String((resolved && resolved.downloadUrl) || buildFallbackDownloadUrl(descriptor) || "").trim();
  if (!url) {
    toast(t("fileMenu.downloadUnavailable", "This file cannot be downloaded."), "error");
    return;
  }
  var link = document.createElement("a");
  link.href = url;
  link.download = String((resolved && resolved.name) || descriptor.name || "file");
  link.rel = "noreferrer";
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  setTimeout(function () { if (link.parentNode) link.parentNode.removeChild(link); }, 100);
}

async function runDesktopOrApi(desktopCall, apiUrl, apiBody, fallbackError) {
  if (desktopCall) {
    try {
      var res = await desktopCall();
      if (res && (res.ok === true || res.cancelled === true)) return;
      throw new Error((res && res.error) || fallbackError);
    } catch (err) {
      toast(errorMessage(err, fallbackError), "error");
      return;
    }
  }
  try {
    await postJson(apiUrl, apiBody);
  } catch (err) {
    toast(errorMessage(err, fallbackError), "error");
  }
}

export async function revealFileAction(descriptor, cachedResolved, t) {
  var resolved = await ensureResolvedFile(descriptor, cachedResolved);
  var localPath = String((resolved && resolved.path) || "").trim();
  var desktop = window.cyrene;
  var fallback = t("fileMenu.revealFailed", "Could not show the file in its folder.");
  var call = localPath && desktop && typeof desktop.showItemInFolder === "function"
    ? function () { return desktop.showItemInFolder(localPath); }
    : null;
  await runDesktopOrApi(call, "/api/workbench/files/reveal", descriptor, fallback);
}

export async function openFileDefaultAction(descriptor, cachedResolved, t) {
  var resolved = await ensureResolvedFile(descriptor, cachedResolved);
  var localPath = String((resolved && resolved.path) || "").trim();
  var desktop = window.cyrene;
  var fallback = t("fileMenu.openFailed", "Could not open the file.");
  var call = localPath && desktop && typeof desktop.openPath === "function"
    ? function () { return desktop.openPath(localPath); }
    : null;
  await runDesktopOrApi(call, "/api/workbench/files/open", descriptor, fallback);
}

export async function openUrlDefaultAction(descriptor, t) {
  var url = String((descriptor && descriptor.url) || "").trim();
  if (!url) return;
  var desktop = window.cyrene;
  var fallback = t("urlMenu.openFailed", "Could not open the URL.");
  if (desktop && typeof desktop.openExternalUrl === "function") {
    await runDesktopOrApi(function () { return desktop.openExternalUrl(url); }, "", null, fallback);
    return;
  }
  try {
    if (window.open(url, "_blank", "noopener,noreferrer")) return;
  } catch (_) {}
  await runDesktopOrApi(null, "/api/workbench/files/open", { externalUrl: url }, fallback);
}

export async function openUrlInBuiltInBrowserAction(descriptor, onOpenBuiltIn, t) {
  if (typeof onOpenBuiltIn === "function") {
    onOpenBuiltIn(descriptor);
    return;
  }
  var url = String((descriptor && descriptor.url) || "").trim();
  var chatId = String((descriptor && descriptor.chatId) || "").trim();
  var bridge = window.cyrene && window.cyrene.browser;
  if (!url || !chatId || !bridge || typeof bridge.createTab !== "function") {
    toast(t("urlMenu.builtInBrowserUnavailable", "Built-in browser is unavailable here."), "warning");
    return;
  }
  try {
    var result = await bridge.createTab({ sessionId: chatId, url: url, activate: true });
    if (result && result.ok === false) throw new Error(String(result.error || "browser_open_failed"));
    window.dispatchEvent(new CustomEvent("cyrene:browser-copied-to-chat", {
      detail: { targetChatId: chatId, url: url, title: String(descriptor.title || "") },
    }));
  } catch (err) {
    toast(errorMessage(err, t("urlMenu.openFailed", "Could not open the URL.")), "error");
  }
}

function emptyAppsResult(canChoose) {
  return { ok: false, apps: [], canChooseApp: !!canChoose, nativeDialog: false };
}

export async function listOpenWithAppsAction(kind, descriptor, cachedResolved) {
  var desktop = window.cyrene;
  var hasDesktopList = Boolean(desktop && typeof desktop.listOpenWithApps === "function");
  if (kind === "url") {
    var url = String((descriptor && descriptor.url) || "").trim();
    if (!url) return emptyAppsResult(false);
    if (hasDesktopList) {
      return desktop.listOpenWithApps({ url: url }).catch(function () { return emptyAppsResult(true); });
    }
    return postJson("/api/workbench/files/open-with-apps", { externalUrl: url }).catch(function () { return emptyAppsResult(false); });
  }
  var resolved = await ensureResolvedFile(descriptor, cachedResolved);
  var localPath = String((resolved && resolved.path) || "").trim();
  if (localPath && hasDesktopList) {
    return desktop.listOpenWithApps({ path: localPath }).catch(function () { return emptyAppsResult(true); });
  }
  return postJson("/api/workbench/files/open-with-apps", descriptor).catch(function () { return emptyAppsResult(false); });
}

export async function openWithAppAction(kind, descriptor, cachedResolved, appPath, options, t) {
  var desktop = window.cyrene;
  var hasDesktop = Boolean(desktop && typeof desktop.openWith === "function");
  var opts = options && typeof options === "object" ? options : {};
  var fallback = t("fileMenu.openWithFailed", "Could not open with the selected application.");

  if (kind === "url") {
    var url = String((descriptor && descriptor.url) || "").trim();
    if (!url) return;
    if (hasDesktop) {
      await runDesktopOrApi(function () { return desktop.openWith({ url: url }, { appPath: appPath || "", choose: opts.choose }); }, "", null, fallback);
      return;
    }
    if (!appPath) { toast(t("fileMenu.chooseAppDesktopOnly", "Choosing a custom application requires the desktop app."), "info"); return; }
    await runDesktopOrApi(null, "/api/workbench/files/open-with", { externalUrl: url, appPath: appPath }, fallback);
    return;
  }

  var resolved = await ensureResolvedFile(descriptor, cachedResolved);
  var localPath = String((resolved && resolved.path) || "").trim();
  if (localPath && hasDesktop) {
    await runDesktopOrApi(function () { return desktop.openWith({ path: localPath }, { appPath: appPath || "", choose: opts.choose }); }, "", null, fallback);
    return;
  }
  if (!appPath) { toast(t("fileMenu.chooseAppDesktopOnly", "Choosing a custom application requires the desktop app."), "info"); return; }
  await runDesktopOrApi(null, "/api/workbench/files/open-with", Object.assign({}, descriptor, { appPath: appPath }), fallback);
}
