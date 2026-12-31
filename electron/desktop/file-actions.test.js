const test = require('node:test');
const assert = require('node:assert/strict');
const {
  createAttachmentPickerHandlers,
  createFileActionHandlers,
  isImageAttachmentPath,
  isJunkAppBundlePath,
  isSafeExternalUrl,
  mimeTypeForAttachmentPath,
  normalizeDiscoveredApps,
  shouldAttachOpenDialogToOwner,
} = require('./file-actions');

test('isSafeExternalUrl allows http, https, and mailto while rejecting unsafe schemes', () => {
  assert.equal(isSafeExternalUrl('https://example.com/a?b=1'), true);
  assert.equal(isSafeExternalUrl('http://127.0.0.1:3000/preview'), true);
  assert.equal(isSafeExternalUrl('mailto:test@example.com'), true);
  assert.equal(isSafeExternalUrl('javascript:alert(1)'), false);
  assert.equal(isSafeExternalUrl('file:///etc/passwd'), false);
  assert.equal(isSafeExternalUrl(''), false);
});

test('normalizeDiscoveredApps filters cache/updater bundles, deduplicates names, and puts default first', () => {
  const apps = normalizeDiscoveredApps(
    [
      { name: 'Google Chrome for Testing', path: '/Users/u/.cache/puppeteer/Google Chrome for Testing.app' },
      { name: 'Quark', path: '/Users/u/Library/Application Support/Quark/updates/Quark.app' },
      { name: 'Quark', path: '/Applications/Quark.app' },
      { name: 'Google Chrome', path: '/Applications/Google Chrome.app' },
      { name: 'Safari', path: '/System/Volumes/Preboot/Cryptexes/App/System/Applications/Safari.app' },
      { name: 'Chromium', path: '/Users/u/.cursor/extensions/foo/node_modules/puppeteer/.local-chromium/Chromium.app' },
    ],
    '/System/Volumes/Preboot/Cryptexes/App/System/Applications/Safari.app',
    { homeDir: '/Users/u' }
  );
  assert.equal(isJunkAppBundlePath('/Users/u/.cache/puppeteer/Chrome.app'), true);
  assert.deepEqual(
    apps.map((a) => ({ name: a.name, path: a.path, isDefault: a.isDefault })),
    [
      { name: 'Safari', path: '/System/Volumes/Preboot/Cryptexes/App/System/Applications/Safari.app', isDefault: true },
      { name: 'Google Chrome', path: '/Applications/Google Chrome.app', isDefault: false },
      { name: 'Quark', path: '/Applications/Quark.app', isDefault: false },
    ]
  );
});

test('createFileActionHandlers supports showItemInFolder, openPath, openExternalUrl, listOpenWithApps, and openWith', async () => {
  const calls = [];
  const existing = new Set(['/tmp/report.html', '/Applications/Google Chrome.app']);
  const handlers = createFileActionHandlers({
    fs: { existsSync: (p) => existing.has(p) },
    shell: {
      showItemInFolder: (p) => calls.push(['reveal', p]),
      openPath: async (p) => { calls.push(['openPath', p]); return ''; },
      openExternal: async (u) => calls.push(['openExternal', u]),
    },
    app: {
      getFileIcon: async (p) => ({ toDataURL: () => 'data:image/png;base64,' + p }),
    },
    dialog: {
      showOpenDialog: async () => ({ canceled: false, filePaths: ['/Applications/Google Chrome.app'] }),
    },
    execFile: (cmd, args, _opts, cb) => {
      calls.push(['execFile', cmd, args]);
      if (cmd === 'osascript') {
        const script = String(args[3] || '');
        if (script.includes('iconForFile')) {
          cb(null, JSON.stringify({
            '/Applications/Google Chrome.app': 'data:image/png;base64,iVBORw0KGgo=',
          }), '');
          return;
        }
        cb(null, JSON.stringify({
          defaultApp: '/Applications/Google Chrome.app',
          apps: [{ name: 'Google Chrome', path: '/Applications/Google Chrome.app' }],
        }), '');
        return;
      }
      cb(null, '', '');
    },
    platform: 'darwin',
    desktopT: (key) => key,
  });

  assert.deepEqual(handlers.showItemInFolder(null, { path: '/tmp/report.html' }), { ok: true });
  assert.deepEqual(await handlers.openPath(null, { path: '/tmp/report.html' }), { ok: true });
  assert.deepEqual(await handlers.openExternalUrl(null, { url: 'https://example.com' }), { ok: true });
  assert.equal((await handlers.openExternalUrl(null, { url: 'javascript:alert(1)' })).ok, false);

  const listed = await handlers.listOpenWithApps(null, { path: '/tmp/report.html' });
  assert.equal(listed.ok, true);
  assert.equal(listed.apps.length, 1);
  assert.equal(listed.apps[0].name, 'Google Chrome');
  assert.equal(listed.apps[0].isDefault, true);
  assert.ok(listed.apps[0].icon.startsWith('data:image/png;base64,'));

  const openedSpecific = await handlers.openWith(null, {
    path: '/tmp/report.html',
    appPath: '/Applications/Google Chrome.app',
  });
  assert.deepEqual(openedSpecific, { ok: true });

  const openedUrlWith = await handlers.openWith(null, {
    url: 'https://example.com',
    appPath: '/Applications/Google Chrome.app',
  });
  assert.deepEqual(openedUrlWith, { ok: true });

  const openedDialog = await handlers.openWith(null, { path: '/tmp/report.html' });
  assert.deepEqual(openedDialog, { ok: true });
  assert.deepEqual(calls.at(-1), ['execFile', 'open', ['-a', '/Applications/Google Chrome.app', '/tmp/report.html']]);
});

test('shouldAttachOpenDialogToOwner avoids macOS sheet overhead on normal windows but attaches on Quick Chat or fullscreen', () => {
  const normalWin = { isAlwaysOnTop: () => false, isFullScreen: () => false };
  const quickChatWin = { isAlwaysOnTop: () => true, isFullScreen: () => false };
  const fullScreenWin = { isAlwaysOnTop: () => false, isFullScreen: () => true };

  assert.equal(shouldAttachOpenDialogToOwner(normalWin, 'darwin'), false);
  assert.equal(shouldAttachOpenDialogToOwner(quickChatWin, 'darwin'), true);
  assert.equal(shouldAttachOpenDialogToOwner(fullScreenWin, 'darwin'), true);
  assert.equal(shouldAttachOpenDialogToOwner(normalWin, 'win32'), true);
  assert.equal(shouldAttachOpenDialogToOwner(normalWin, 'linux'), true);
  assert.equal(shouldAttachOpenDialogToOwner(null, 'win32'), false);
});

test('createAttachmentPickerHandlers opens native dialog cleanly and redeems single-use upload tokens', async () => {
  const dialogCalls = [];
  const fetchCalls = [];
  const existing = new Set(['/tmp/notes.pdf', '/tmp/photo.png']);
  const normalWin = { isAlwaysOnTop: () => false, isFullScreen: () => false };

  const handlers = createAttachmentPickerHandlers({
    fs: { existsSync: (p) => existing.has(p) },
    openAsBlob: async (filePath, opts) => ({ filePath, type: opts && opts.type || '' }),
    dialog: {
      showOpenDialog: async (...args) => {
        dialogCalls.push(args);
        return { canceled: false, filePaths: ['/tmp/notes.pdf', '/tmp/photo.png'] };
      },
    },
    FormData: class FakeFormData {
      constructor() { this.entries = []; }
      append(name, value, filename) { this.entries.push([name, value, filename]); }
    },
    fetch: async (url, init) => {
      fetchCalls.push({ url, init });
      return { ok: true, status: 200, json: async () => ({ files: [{ id: 'u1_notes.pdf', name: 'notes.pdf' }] }) };
    },
    platform: 'darwin',
    getOwnerWindow: () => normalWin,
    getBackendPort: () => 8765,
    getAuthToken: () => 'secret-token',
    desktopT: (key) => key,
  });

  assert.equal(isImageAttachmentPath('/tmp/photo.PNG'), true);
  assert.equal(isImageAttachmentPath('/tmp/notes.pdf'), false);
  assert.equal(mimeTypeForAttachmentPath('/tmp/notes.pdf'), 'application/pdf');
  assert.equal(mimeTypeForAttachmentPath('/tmp/photo.png'), 'image/png');

  const senderEvent = { sender: { id: 42 } };
  const picked = await handlers.pickAttachments(senderEvent, { allowFiles: true, allowImages: false, title: 'Add attachment' });
  assert.equal(dialogCalls.length, 1);
  // Standalone panel on normal macOS window (no owner argument, no filters)
  assert.equal(dialogCalls[0].length, 1);
  assert.equal(dialogCalls[0][0].filters, undefined);
  assert.deepEqual(dialogCalls[0][0].properties, ['openFile', 'multiSelections']);
  assert.equal(picked.canceled, false);
  assert.equal(picked.count, 1);
  assert.equal(picked.rejectedImages, true);
  assert.equal(picked.rejectedFiles, false);
  assert.ok(picked.token);

  // Wrong sender cannot redeem token
  const wrongSender = await handlers.uploadPickedAttachments({ sender: { id: 99 } }, { token: picked.token });
  assert.equal(wrongSender.ok, false);

  // Valid sender redeems token and uploads to local backend with auth header
  const uploaded = await handlers.uploadPickedAttachments(senderEvent, { token: picked.token });
  assert.equal(uploaded.ok, true);
  assert.deepEqual(uploaded.files, [{ id: 'u1_notes.pdf', name: 'notes.pdf' }]);
  assert.equal(fetchCalls.length, 1);
  assert.equal(fetchCalls[0].url, 'http://127.0.0.1:8765/api/workbench/uploads');
  assert.equal(fetchCalls[0].init.headers['X-Cyrene-Token'], 'secret-token');
  assert.deepEqual(fetchCalls[0].init.body.entries, [
    ['files', { filePath: '/tmp/notes.pdf', type: 'application/pdf' }, 'notes.pdf'],
  ]);

  // Token is single-use
  const replay = await handlers.uploadPickedAttachments(senderEvent, { token: picked.token });
  assert.equal(replay.ok, false);

  // Image-only agent passes image extension filters
  await handlers.pickAttachments(senderEvent, { allowFiles: false, allowImages: true });
  assert.equal(dialogCalls.length, 2);
  assert.ok(Array.isArray(dialogCalls[1][0].filters));
  assert.ok(dialogCalls[1][0].filters[0].extensions.includes('png'));
});
