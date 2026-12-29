const test = require('node:test');
const assert = require('node:assert/strict');
const {
  createFileActionHandlers,
  isJunkAppBundlePath,
  isSafeExternalUrl,
  normalizeDiscoveredApps,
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
