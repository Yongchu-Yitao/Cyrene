const crypto = require('crypto');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { execFile, spawn } = require('child_process');

const ATTACHMENT_IMAGE_EXTENSIONS = ['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'svg', 'heic', 'heif'];
const ATTACHMENT_IMAGE_EXT_SET = new Set(ATTACHMENT_IMAGE_EXTENSIONS.map((ext) => '.' + ext));
const ATTACHMENT_PICK_TTL_MS = 60 * 1000;
const ATTACHMENT_UPLOAD_TIMEOUT_MS = 120 * 1000;
const ATTACHMENT_MIME_BY_EXT = Object.freeze({
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.webp': 'image/webp',
  '.bmp': 'image/bmp',
  '.svg': 'image/svg+xml',
  '.heic': 'image/heic',
  '.heif': 'image/heif',
  '.pdf': 'application/pdf',
  '.txt': 'text/plain',
  '.md': 'text/markdown',
  '.csv': 'text/csv',
  '.json': 'application/json',
  '.html': 'text/html',
  '.htm': 'text/html',
  '.xml': 'application/xml',
  '.mp3': 'audio/mpeg',
  '.wav': 'audio/wav',
  '.m4a': 'audio/mp4',
  '.ogg': 'audio/ogg',
  '.mp4': 'video/mp4',
  '.mov': 'video/quicktime',
  '.webm': 'video/webm',
  '.zip': 'application/zip',
  '.doc': 'application/msword',
  '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  '.xls': 'application/vnd.ms-excel',
  '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  '.ppt': 'application/vnd.ms-powerpoint',
  '.pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
});

const ALLOWED_EXTERNAL_PROTOCOLS = new Set(['http:', 'https:', 'mailto:']);
const JUNK_APP_PATH_PATTERNS = [
  /\/\.cache\//i,
  /\/updates\//i,
  /\/\.playwright-browsers\//i,
  /\/\.local-chromium\//i,
  /\/node_modules\//i,
  /\/Contents\/Frameworks\//i,
  /\/Contents\/Helpers\//i,
];

const FILE_ACTION_MESSAGES = Object.freeze({
  en: {
    filePathRequired: 'File path is required.',
    fileNoLongerExists: 'File no longer exists.',
    invalidUrl: 'Invalid URL.',
    chooseApplicationTitle: 'Choose application',
    applicationsFilterName: 'Applications',
    applicationNoLongerExists: 'The selected application no longer exists.',
    openWithFailed: 'Could not open with the selected application.',
    chooseAttachmentsTitle: 'Add attachment',
    imagesFilterName: 'Images',
  },
  zh: {
    filePathRequired: '必须提供文件路径。',
    fileNoLongerExists: '文件已不存在。',
    invalidUrl: '无效的网址。',
    chooseApplicationTitle: '选择应用程序',
    applicationsFilterName: '应用程序',
    applicationNoLongerExists: '所选应用程序已不存在。',
    openWithFailed: '无法使用所选应用程序打开。',
    chooseAttachmentsTitle: '添加附件',
    imagesFilterName: '图片',
  },
});

const MACOS_JXA_LIST_APPS = [
  'ObjC.import("AppKit");',
  'function run(argv) {',
  '  var kind = String(argv[0] || "file");',
  '  var value = String(argv[1] || "");',
  '  if (!value) return JSON.stringify({ defaultApp: "", apps: [] });',
  '  var url = kind === "url" ? $.NSURL.URLWithString(value) : $.NSURL.fileURLWithPath(value);',
  '  if (!url) return JSON.stringify({ defaultApp: "", apps: [] });',
  '  var ws = $.NSWorkspace.sharedWorkspace;',
  '  var fm = $.NSFileManager.defaultManager;',
  '  var defUrl = ws.URLForApplicationToOpenURL(url);',
  '  var urls = ws.URLsForApplicationsToOpenURL(url);',
  '  var defaultApp = defUrl ? String(ObjC.unwrap(defUrl.path) || "") : "";',
  '  var apps = [];',
  '  if (urls) {',
  '    for (var i = 0; i < urls.count; i += 1) {',
  '      var item = urls.objectAtIndex(i);',
  '      var appPath = String(ObjC.unwrap(item.path) || "");',
  '      if (!appPath) continue;',
  '      var name = String(ObjC.unwrap(fm.displayNameAtPath(appPath)) || "");',
  '      apps.push({ name: name, path: appPath });',
  '    }',
  '  }',
  '  return JSON.stringify({ defaultApp: defaultApp, apps: apps });',
  '}',
].join('\n');

const MACOS_JXA_RENDER_ICONS = [
  'ObjC.import("AppKit");',
  'function renderIcon(ws, appPath) {',
  '  try {',
  '    var img = ws.iconForFile(appPath);',
  '    if (!img) return "";',
  '    var px = 32;',
  '    var rep = $.NSBitmapImageRep.alloc.initWithBitmapDataPlanesPixelsWidePixelsHighBitsPerSampleSamplesPerPixelHasAlphaIsPlanarColorSpaceNameBytesPerRowBitsPerPixel(',
  '      null, px, px, 8, 4, true, false, $.NSCalibratedRGBColorSpace, 0, 0',
  '    );',
  '    if (!rep) return "";',
  '    rep.size = $.NSMakeSize(px, px);',
  '    $.NSGraphicsContext.saveGraphicsState;',
  '    var ctx = $.NSGraphicsContext.graphicsContextWithBitmapImageRep(rep);',
  '    $.NSGraphicsContext.setCurrentContext(ctx);',
  '    img.drawInRectFromRectOperationFraction($.NSMakeRect(0, 0, px, px), $.NSZeroRect, $.NSCompositingOperationSourceOver, 1.0);',
  '    ctx.flushGraphics;',
  '    $.NSGraphicsContext.restoreGraphicsState;',
  '    var png = rep.representationUsingTypeProperties($.NSBitmapImageFileTypePNG, $({}));',
  '    return png ? "data:image/png;base64," + String(ObjC.unwrap(png.base64EncodedStringWithOptions(0)) || "") : "";',
  '  } catch (e) { return ""; }',
  '}',
  'function run(argv) {',
  '  var ws = $.NSWorkspace.sharedWorkspace;',
  '  var icons = {};',
  '  for (var i = 0; i < argv.length; i += 1) {',
  '    var p = String(argv[i] || "");',
  '    if (p) icons[p] = renderIcon(ws, p);',
  '  }',
  '  return JSON.stringify(icons);',
  '}',
].join('\n');

function translateMessage(key, deps) {
  const settings = deps.readDesktopSettings();
  const translated = deps.desktopT ? deps.desktopT(key, settings) : '';
  if (translated && translated !== key) return translated;
  const lang = String(settings && settings.language || '').toLowerCase();
  const dict = lang.startsWith('zh') ? FILE_ACTION_MESSAGES.zh : FILE_ACTION_MESSAGES.en;
  return dict[key] || FILE_ACTION_MESSAGES.en[key] || key;
}

function isSafeExternalUrl(raw) {
  const text = String(raw || '').trim();
  if (!text) return false;
  try {
    return ALLOWED_EXTERNAL_PROTOCOLS.has(new URL(text).protocol);
  } catch (_) {
    return false;
  }
}

function isJunkAppBundlePath(appPath) {
  const normalized = String(appPath || '').replace(/\\/g, '/');
  return JUNK_APP_PATH_PATTERNS.some((pattern) => pattern.test(normalized));
}

function appBundlePriority(appPath, isDefault, homeDir) {
  if (isDefault) return 0;
  const normalized = String(appPath || '').replace(/\\/g, '/');
  if (normalized.startsWith('/Applications/')) return 1;
  if (normalized.startsWith('/System/Applications/')) return 2;
  if (normalized.startsWith('/System/Volumes/Preboot/Cryptexes/App/System/Applications/')) return 2;
  if (homeDir && normalized.startsWith(homeDir.replace(/\\/g, '/') + '/Applications/')) return 3;
  if (normalized.startsWith('/System/Library/CoreServices/')) return 4;
  return 5;
}

function buildAppCandidate(item, defaultNorm, homeDir) {
  const appPath = String(item && item.path || '').trim();
  if (!appPath) return null;
  const isDefault = Boolean(defaultNorm && appPath === defaultNorm);
  if (!isDefault && isJunkAppBundlePath(appPath)) return null;
  const fallbackName = path.basename(appPath, '.app');
  const rawName = String(item && item.name || fallbackName).trim();
  const name = rawName.replace(/\.app$/i, '') || fallbackName;
  return { name, path: appPath, isDefault, priority: appBundlePriority(appPath, isDefault, homeDir) };
}

function normalizeDiscoveredApps(rawApps, defaultAppPath, options = {}) {
  const limit = Number(options.limit) || 14;
  const homeDir = String(options.homeDir || os.homedir() || '');
  const defaultNorm = String(defaultAppPath || '').trim();
  const byName = new Map();
  for (const item of Array.isArray(rawApps) ? rawApps : []) {
    const candidate = buildAppCandidate(item, defaultNorm, homeDir);
    if (!candidate) continue;
    const key = candidate.name.toLowerCase();
    const existing = byName.get(key);
    if (!existing || candidate.priority < existing.priority) byName.set(key, candidate);
  }
  return Array.from(byName.values())
    .sort((a, b) => (a.priority - b.priority) || a.name.localeCompare(b.name))
    .slice(0, limit)
    .map(({ name, path: appPath, isDefault }) => ({ name, path: appPath, isDefault, icon: '' }));
}

function parseJxaAppsOutput(stdout) {
  const text = String(stdout || '').trim();
  if (!text) return { defaultApp: '', apps: [] };
  try {
    const parsed = JSON.parse(text);
    return {
      defaultApp: String(parsed && parsed.defaultApp || ''),
      apps: Array.isArray(parsed && parsed.apps) ? parsed.apps : [],
    };
  } catch (_) {
    return { defaultApp: '', apps: [] };
  }
}

function execFileAsync(execFileFn, command, args, options) {
  return new Promise((resolve, reject) => {
    execFileFn(command, args, options, (error, stdout, stderr) => {
      if (error) reject(error);
      else resolve({ stdout: String(stdout || ''), stderr: String(stderr || '') });
    });
  });
}

function resolveTargetForAction(info, deps) {
  const rawUrl = String(info && info.url || '').trim();
  if (rawUrl) {
    return isSafeExternalUrl(rawUrl)
      ? { ok: true, kind: 'url', target: rawUrl }
      : { ok: false, error: translateMessage('invalidUrl', deps) };
  }
  const rawPath = String(info && info.path || '').trim();
  if (!rawPath) return { ok: false, error: translateMessage('filePathRequired', deps) };
  const resolved = path.resolve(rawPath);
  if (!deps.fs.existsSync(resolved)) {
    return { ok: false, error: translateMessage('fileNoLongerExists', deps) };
  }
  return { ok: true, kind: 'file', target: resolved };
}

async function fetchMacOsIcons(paths, deps) {
  const missing = paths.filter((p) => p && !deps.iconCache.has(p));
  if (!missing.length) return;
  try {
    const { stdout } = await execFileAsync(
      deps.execFile,
      'osascript',
      ['-l', 'JavaScript', '-e', MACOS_JXA_RENDER_ICONS, ...missing],
      { timeout: 6000, maxBuffer: 4 * 1024 * 1024 }
    );
    const parsed = JSON.parse(String(stdout || '{}'));
    for (const p of missing) {
      const dataUrl = String(parsed && parsed[p] || '');
      if (dataUrl.startsWith('data:image/png;base64,')) deps.iconCache.set(p, dataUrl);
    }
  } catch (_) {}
}

async function attachAppIcons(apps, deps) {
  if (!apps.length) return apps;
  if (deps.platform === 'darwin') {
    await fetchMacOsIcons(apps.map((entry) => entry.path), deps);
    return apps.map((entry) => ({ ...entry, icon: deps.iconCache.get(entry.path) || '' }));
  }
  if (!deps.app || typeof deps.app.getFileIcon !== 'function') return apps;
  return Promise.all(apps.map(async (entry) => {
    try {
      const icon = await deps.app.getFileIcon(entry.path, { size: 'small' });
      const dataUrl = icon && typeof icon.toDataURL === 'function' ? icon.toDataURL() : '';
      return { ...entry, icon: dataUrl };
    } catch (_) {
      return entry;
    }
  }));
}

async function pickApplicationDialog(event, deps) {
  const owner = deps.getOwnerWindow(event);
  const options = {
    title: translateMessage('chooseApplicationTitle', deps),
    properties: ['openFile'],
  };
  const filterName = translateMessage('applicationsFilterName', deps);
  if (deps.platform === 'darwin') {
    options.defaultPath = '/Applications';
    options.filters = [{ name: filterName, extensions: ['app'] }];
  } else if (deps.platform === 'win32') {
    options.filters = [{ name: filterName, extensions: ['exe', 'cmd', 'bat'] }];
  }
  const result = await deps.dialog.showOpenDialog(owner, options);
  return !result.canceled && result.filePaths && result.filePaths.length ? result.filePaths[0] : '';
}

async function launchWithApp(target, appPath, deps) {
  if (deps.platform === 'darwin') {
    await execFileAsync(deps.execFile, 'open', ['-a', appPath, target], { timeout: 10000 });
    return { ok: true };
  }
  const child = deps.spawn(appPath, [target], { detached: true, stdio: 'ignore' });
  if (child && typeof child.unref === 'function') child.unref();
  return { ok: true };
}

async function launchCheckedWithApp(target, appPath, deps) {
  try {
    return await launchWithApp(target, appPath, deps);
  } catch (err) {
    return { ok: false, error: String(err && err.message || translateMessage('openWithFailed', deps)) };
  }
}

async function handleListOpenWithApps(info, deps) {
  const checked = resolveTargetForAction(info, deps);
  if (!checked.ok) return checked;
  if (deps.platform !== 'darwin') {
    return {
      ok: true,
      platform: deps.platform,
      defaultApp: '',
      apps: [],
      canChooseApp: true,
      nativeDialog: deps.platform === 'win32' && checked.kind === 'file',
    };
  }
  try {
    const { stdout } = await execFileAsync(
      deps.execFile,
      'osascript',
      ['-l', 'JavaScript', '-e', MACOS_JXA_LIST_APPS, checked.kind, checked.target],
      { timeout: 6000, maxBuffer: 2 * 1024 * 1024 }
    );
    const parsed = parseJxaAppsOutput(stdout);
    const apps = await attachAppIcons(
      normalizeDiscoveredApps(parsed.apps, parsed.defaultApp, { homeDir: deps.homeDir }),
      deps
    );
    return { ok: true, platform: 'darwin', defaultApp: parsed.defaultApp, apps, canChooseApp: true, nativeDialog: false };
  } catch (_) {
    return { ok: true, platform: 'darwin', defaultApp: '', apps: [], canChooseApp: true, nativeDialog: false };
  }
}

async function handleOpenWith(event, info, deps) {
  const checked = resolveTargetForAction(info, deps);
  if (!checked.ok) return checked;
  const requestedApp = String(info && info.appPath || '').trim();
  if (requestedApp) {
    const resolvedApp = path.resolve(requestedApp);
    if (!deps.fs.existsSync(resolvedApp)) {
      return { ok: false, error: translateMessage('applicationNoLongerExists', deps) };
    }
    return launchCheckedWithApp(checked.target, resolvedApp, deps);
  }
  if (deps.platform === 'win32' && checked.kind === 'file' && !(info && info.choose === 'picker')) {
    const child = deps.spawn('rundll32.exe', ['shell32.dll,OpenAs_RunDLL', checked.target], {
      detached: true,
      stdio: 'ignore',
    });
    if (child && typeof child.unref === 'function') child.unref();
    return { ok: true };
  }
  const picked = await pickApplicationDialog(event, deps);
  if (!picked) return { ok: false, cancelled: true };
  return launchCheckedWithApp(checked.target, picked, deps);
}

function createFileActionHandlers(overrides = {}) {
  const deps = {
    fs: overrides.fs || fs,
    shell: overrides.shell,
    dialog: overrides.dialog,
    app: overrides.app,
    execFile: overrides.execFile || execFile,
    spawn: overrides.spawn || spawn,
    platform: overrides.platform || process.platform,
    homeDir: overrides.homeDir || os.homedir(),
    iconCache: overrides.iconCache || new Map(),
    readDesktopSettings: overrides.readDesktopSettings || (() => ({})),
    desktopT: overrides.desktopT || null,
    getOwnerWindow: overrides.getOwnerWindow || (() => null),
  };
  return {
    showItemInFolder: (_event, info) => {
      const checked = resolveTargetForAction({ path: info && info.path }, deps);
      if (!checked.ok) return checked;
      deps.shell.showItemInFolder(checked.target);
      return { ok: true };
    },
    openPath: async (_event, info) => {
      const checked = resolveTargetForAction({ path: info && info.path }, deps);
      if (!checked.ok) return checked;
      const err = await deps.shell.openPath(checked.target);
      return err ? { ok: false, error: err } : { ok: true };
    },
    openExternalUrl: async (_event, info) => {
      const checked = resolveTargetForAction({ url: info && info.url }, deps);
      if (!checked.ok) return checked;
      await deps.shell.openExternal(checked.target);
      return { ok: true };
    },
    listOpenWithApps: (_event, info) => handleListOpenWithApps(info, deps),
    openWith: (event, info) => handleOpenWith(event, info, deps),
  };
}

function registerExtraFileActionIpc(ipcMain, handlers) {
  ipcMain.handle('shell:open-path', handlers.openPath);
  ipcMain.handle('shell:open-external-url', handlers.openExternalUrl);
  ipcMain.handle('shell:list-open-with-apps', handlers.listOpenWithApps);
  ipcMain.handle('shell:open-with', handlers.openWith);
}

function registerFileActionIpc(ipcMain, handlers) {
  ipcMain.handle('shell:show-item-in-folder', handlers.showItemInFolder);
  registerExtraFileActionIpc(ipcMain, handlers);
}

function isImageAttachmentPath(filePath) {
  return ATTACHMENT_IMAGE_EXT_SET.has(path.extname(String(filePath || '')).toLowerCase());
}

function mimeTypeForAttachmentPath(filePath) {
  return ATTACHMENT_MIME_BY_EXT[path.extname(String(filePath || '')).toLowerCase()] || '';
}

function shouldAttachOpenDialogToOwner(owner, platform) {
  if (!owner) return false;
  if (platform !== 'darwin') return true;
  const alwaysOnTop = typeof owner.isAlwaysOnTop === 'function' && owner.isAlwaysOnTop();
  const fullScreen = typeof owner.isFullScreen === 'function' && owner.isFullScreen();
  return Boolean(alwaysOnTop || fullScreen);
}

function senderIdOf(event) {
  return event && event.sender && event.sender.id != null ? String(event.sender.id) : '';
}

function buildAttachmentDialogOptions(info, allowFiles, allowImages, deps) {
  const title = String(info.title || '').trim() || translateMessage('chooseAttachmentsTitle', deps);
  const options = { title, properties: ['openFile', 'multiSelections'] };
  if (!allowFiles && allowImages) {
    options.filters = [{ name: translateMessage('imagesFilterName', deps), extensions: ATTACHMENT_IMAGE_EXTENSIONS }];
  }
  return options;
}

function filterPickedAttachmentPaths(rawPaths, allowFiles, allowImages, fsMod) {
  let rejectedFiles = false;
  let rejectedImages = false;
  const accepted = [];
  for (const rawPath of rawPaths) {
    const resolved = path.resolve(String(rawPath || ''));
    if (!resolved || !fsMod.existsSync(resolved)) continue;
    const isImg = isImageAttachmentPath(resolved);
    if (isImg && !allowImages) { rejectedImages = true; continue; }
    if (!isImg && !allowFiles) { rejectedFiles = true; continue; }
    accepted.push(resolved);
  }
  return { accepted, rejectedFiles, rejectedImages };
}

function attachmentUploadSignal() {
  if (typeof AbortSignal !== 'undefined' && typeof AbortSignal.timeout === 'function') {
    return AbortSignal.timeout(ATTACHMENT_UPLOAD_TIMEOUT_MS);
  }
  return undefined;
}

async function buildAttachmentUploadForm(filePaths, deps) {
  const form = new deps.FormData();
  for (const filePath of filePaths) {
    const type = mimeTypeForAttachmentPath(filePath);
    const blob = await deps.openAsBlob(filePath, type ? { type } : undefined);
    form.append('files', blob, path.basename(filePath));
  }
  return form;
}

async function uploadAttachmentPathsToBackend(filePaths, deps) {
  const port = Number(deps.getBackendPort() || 0);
  if (!port) return { ok: false, error: 'Backend service is unavailable' };
  const form = await buildAttachmentUploadForm(filePaths, deps);
  const authToken = String(deps.getAuthToken() || '');
  const headers = authToken ? { 'X-Cyrene-Token': authToken } : {};
  const response = await deps.fetch(`http://127.0.0.1:${port}/api/workbench/uploads`, {
    method: 'POST', headers, body: form, signal: attachmentUploadSignal(),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) return { ok: false, error: String(payload.error || ('HTTP ' + response.status)) };
  return { ok: true, files: Array.isArray(payload.files) ? payload.files : [] };
}

function createAttachmentPickerHandlers(overrides = {}) {
  const deps = {
    fs: overrides.fs || fs,
    openAsBlob: overrides.openAsBlob || fs.openAsBlob,
    dialog: overrides.dialog,
    fetch: overrides.fetch || global.fetch,
    FormData: overrides.FormData || global.FormData,
    platform: overrides.platform || process.platform,
    readDesktopSettings: overrides.readDesktopSettings || (() => ({})),
    desktopT: overrides.desktopT || null,
    getOwnerWindow: overrides.getOwnerWindow || (() => null),
    getBackendPort: overrides.getBackendPort || (() => 0),
    getAuthToken: overrides.getAuthToken || (() => ''),
    pickTtlMs: overrides.pickTtlMs || ATTACHMENT_PICK_TTL_MS,
  };
  const pendingPicks = new Map();

  function storePendingPick(senderId, filePaths) {
    const token = crypto.randomBytes(16).toString('hex');
    const timer = setTimeout(() => { pendingPicks.delete(token); }, deps.pickTtlMs);
    if (timer && typeof timer.unref === 'function') timer.unref();
    pendingPicks.set(token, { senderId, filePaths, timer });
    return token;
  }

  async function pickAttachments(event, info = {}) {
    const allowFiles = info.allowFiles !== false;
    const allowImages = info.allowImages !== false;
    const empty = { canceled: true, token: '', count: 0, rejectedFiles: false, rejectedImages: false };
    if (!allowFiles && !allowImages) return empty;
    const owner = deps.getOwnerWindow(event);
    const options = buildAttachmentDialogOptions(info, allowFiles, allowImages, deps);
    const result = shouldAttachOpenDialogToOwner(owner, deps.platform)
      ? await deps.dialog.showOpenDialog(owner, options)
      : await deps.dialog.showOpenDialog(options);
    const rawPaths = !result || result.canceled || !Array.isArray(result.filePaths) ? [] : result.filePaths;
    if (!rawPaths.length) return empty;
    const { accepted, rejectedFiles, rejectedImages } = filterPickedAttachmentPaths(rawPaths, allowFiles, allowImages, deps.fs);
    if (!accepted.length) return { canceled: false, token: '', count: 0, rejectedFiles, rejectedImages };
    return { canceled: false, token: storePendingPick(senderIdOf(event), accepted), count: accepted.length, rejectedFiles, rejectedImages };
  }

  async function uploadPickedAttachments(event, info = {}) {
    const token = String(info && info.token || '').trim();
    const entry = token ? pendingPicks.get(token) : null;
    if (!entry || entry.senderId !== senderIdOf(event)) {
      return { ok: false, error: 'Attachment selection expired' };
    }
    pendingPicks.delete(token);
    if (entry.timer) clearTimeout(entry.timer);
    return uploadAttachmentPathsToBackend(entry.filePaths, deps);
  }

  return { pickAttachments, uploadPickedAttachments };
}

function registerAttachmentPickerIpc(ipcMain, handlers) {
  ipcMain.handle('dialog:pick-attachments', handlers.pickAttachments);
  ipcMain.handle('dialog:upload-picked-attachments', handlers.uploadPickedAttachments);
}

module.exports = {
  appBundlePriority,
  createAttachmentPickerHandlers,
  createFileActionHandlers,
  isImageAttachmentPath,
  isJunkAppBundlePath,
  isSafeExternalUrl,
  mimeTypeForAttachmentPath,
  normalizeDiscoveredApps,
  parseJxaAppsOutput,
  registerAttachmentPickerIpc,
  registerExtraFileActionIpc,
  registerFileActionIpc,
  shouldAttachOpenDialogToOwner,
};
