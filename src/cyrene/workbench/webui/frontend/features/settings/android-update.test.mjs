import test from 'node:test';
import assert from 'node:assert/strict';
import { harness } from '../chat/hook-harness.test.mjs';

async function about({ android, current = true }) {
  const digest = 'a'.repeat(64);
  const requests = [], navigations = [];
  const h = harness('../settings/about.jsx', {
    React: { createElement: (type, props, ...children) => ({ type, props, children }) },
    workbenchServices: {
      data: () => ({ state: {} }),
      i18n: () => ({ getLang: () => 'en' }),
      feedback: () => ({ confirmModal: async () => true }),
    },
    Toggle: () => null, AboutRelatedIcon: () => null, renderSettingsMarkdown: () => '',
    settingsFetch: async url => {
      requests.push(url);
      return { ok: true, json: async () => url.endsWith('/check')
        ? { update_available: true, latest_version: '1.2.3', checksum_available: true, asset_sha256: digest }
        : { done: true, verified: true, expected_sha256: current ? digest : 'old', actual_sha256: current ? digest : 'old' } };
    },
  });
  h.context.window.CyreneAndroid = android ? {} : undefined;
  h.context.window.location = { assign: url => navigations.push(url) };
  h.run((module, hooks) => {
    hooks.useStateSt = hooks.useWbcState;
    hooks.useEffectSt = hooks.useWbcEffect;
    const section = module.AboutPanel({}).children[0];
    return section.type({ t: key => key });
  });
  await new Promise(resolve => setImmediate(resolve));
  h.flush();
  function find(node) {
    if (node?.props?.className === 'wb-btn') return node;
    return node?.children?.map(find).find(Boolean);
  }
  return { h, requests, navigations, button: find(h.value), digest };
}

test('Android hands a verified update to the native installer on tap only', async () => {
  const { h, requests, navigations, button, digest } = await about({ android: true });
  assert.equal(button.children.at(-1), 'settings.updateInstallApk');
  assert.deepEqual(navigations, []);
  button.props.onClick();
  assert.deepEqual(navigations, ['/install-android-update?sha256=' + digest]);
  assert.ok(!requests.includes('/api/update/restart'));
  h.unmount();
});

test('a stale verified package does not enable Android installation', async () => {
  const { h, button } = await about({ android: true, current: false });
  assert.equal(button.children.at(-1), 'settings.updateToVersion');
  h.unmount();
});

test('desktop keeps restart and install via the host', async () => {
  const { h, requests, navigations, button } = await about({ android: false });
  assert.equal(button.children.at(-1), 'settings.updateRestartNow');
  button.props.onClick();
  await new Promise(resolve => setImmediate(resolve));
  assert.ok(requests.includes('/api/update/restart'));
  assert.deepEqual(navigations, []);
  h.unmount();
});
