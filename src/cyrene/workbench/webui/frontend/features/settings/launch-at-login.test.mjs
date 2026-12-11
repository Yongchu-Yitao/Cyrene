import test from 'node:test';
import assert from 'node:assert/strict';
import { harness } from '../chat/hook-harness.test.mjs';

test('launch at login reads the desktop preference and saves both toggle directions', async () => {
  const updates = [];
  const settings = { supportsLaunchAtLogin: true, launchAtLogin: true, runInBackground: false };
  const h = harness('../settings/general.jsx', {
    React: { createElement: (type, props, ...children) => ({ type, props, children }) },
    ChoiceCards: 'choices', useAgentProxySettings: () => ({}),
    FieldRow: (label, hint, toggle, extra, id) => ({ id, toggle }),
    Toggle: (checked, click, disabled) => ({ checked, click, disabled }),
  });
  h.context.window.cyrene = {
    getDesktopSettings: async () => ({ ...settings }),
    updateDesktopSettings: async patch => {
      updates.push({ ...patch });
      return Object.assign(settings, patch);
    },
  };
  h.run((module, hooks) => {
    hooks.useStateSt = hooks.useWbcState;
    hooks.useEffectSt = hooks.useWbcEffect;
    return module.GeneralPanel({ section: 'general', t: key => key });
  });
  const toggle = () => h.value.children.find(row => row?.id === 'setting-launch-at-login').toggle;
  const settle = async () => { await new Promise(resolve => setImmediate(resolve)); h.flush(); };
  assert.equal(toggle().disabled, true);
  await settle();
  assert.equal(toggle().checked, true);
  for (const enabled of [false, true]) {
    assert.equal(toggle().disabled, false);
    toggle().click();
    await settle();
    assert.equal(toggle().checked, enabled);
  }
  assert.deepEqual(updates, [{ launchAtLogin: false }, { launchAtLogin: true }]);
  h.unmount();
});
