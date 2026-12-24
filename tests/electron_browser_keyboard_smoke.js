'use strict';

const assert = require('node:assert/strict');
const { app, BrowserWindow } = require('electron');
const {
  CANONICAL_MODIFIER_ORDER,
  parseKeySpec,
  shouldSendCharEvent,
} = require('../electron/browser/browser-keyboard');

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function mergeModifiers(set, extra = []) {
  const merged = new Set(set);
  for (const mod of extra) {
    if (mod) merged.add(mod);
  }
  return CANONICAL_MODIFIER_ORDER.filter((mod) => merged.has(mod));
}

function modifierKeyCode(mod) {
  return { control: 'Control', alt: 'Alt', shift: 'Shift', meta: 'Meta' }[mod] || '';
}

async function sendKeyPress(wc, rawKey, modifiers = [], heldModifiers = new Set()) {
  const spec = parseKeySpec(rawKey, modifiers, { allowChord: true });
  assert.equal(spec.ok, true, `parseKeySpec failed for ${rawKey}: ${spec.error}`);
  const transient = spec.modifiers.filter((mod) => !heldModifiers.has(mod) && mod !== spec.modifierName);
  const baseMods = mergeModifiers(heldModifiers, spec.modifiers);
  const hasCommandMod = baseMods.some((mod) => mod === 'control' || mod === 'alt' || mod === 'meta');
  const eventMods = (!hasCommandMod && spec.impliedShift)
    ? mergeModifiers(new Set(baseMods), ['shift'])
    : baseMods;

  if (spec.isUnicodeChar && !hasCommandMod) {
    await wc.insertText(spec.charKeyCode);
    await wait(20);
    return;
  }

  const pressed = [];
  try {
    for (const mod of transient) {
      pressed.push(mod);
      wc.sendInputEvent({ type: 'keyDown', keyCode: modifierKeyCode(mod), modifiers: mergeModifiers(heldModifiers, pressed) });
    }
    const downMods = spec.modifierName ? mergeModifiers(new Set(eventMods), [spec.modifierName]) : eventMods;
    wc.sendInputEvent(downMods.length ? { type: 'keyDown', keyCode: spec.electronKeyCode, modifiers: downMods } : { type: 'keyDown', keyCode: spec.electronKeyCode });
    if (shouldSendCharEvent(spec, eventMods)) {
      wc.sendInputEvent(eventMods.length ? { type: 'char', keyCode: spec.charKeyCode, modifiers: eventMods } : { type: 'char', keyCode: spec.charKeyCode });
    }
    const upMods = spec.modifierName ? eventMods.filter((mod) => mod !== spec.modifierName) : eventMods;
    wc.sendInputEvent(upMods.length ? { type: 'keyUp', keyCode: spec.electronKeyCode, modifiers: upMods } : { type: 'keyUp', keyCode: spec.electronKeyCode });
  } finally {
    while (pressed.length) {
      const mod = pressed.pop();
      const remaining = mergeModifiers(heldModifiers, pressed);
      wc.sendInputEvent(remaining.length ? { type: 'keyUp', keyCode: modifierKeyCode(mod), modifiers: remaining } : { type: 'keyUp', keyCode: modifierKeyCode(mod) });
    }
  }
  await wait(25);
}

async function sendKeyType(wc, text, heldModifiers = new Set()) {
  const chars = Array.from(text);
  const baseMods = mergeModifiers(heldModifiers);
  const hasCommandMod = baseMods.some((mod) => mod === 'control' || mod === 'alt' || mod === 'meta');
  for (let i = 0; i < chars.length; i += 1) {
    const ch = chars[i];
    if (ch === '\r') {
      if (chars[i + 1] === '\n') continue;
      await sendKeyPress(wc, 'Enter', [], heldModifiers);
    } else if (ch === '\n') {
      await sendKeyPress(wc, 'Enter', [], heldModifiers);
    } else if (ch === '\t') {
      await sendKeyPress(wc, 'Tab', [], heldModifiers);
    } else {
      const cp = ch.codePointAt(0);
      if (cp >= 0x20 && cp <= 0x7e) {
        await sendKeyPress(wc, ch, [], heldModifiers);
      } else if (!hasCommandMod) {
        await wc.insertText(ch);
      }
    }
  }
  await wait(40);
}

async function main() {
  await app.whenReady();
  const win = new BrowserWindow({
    width: 640,
    height: 480,
    show: false,
    webPreferences: { contextIsolation: true, sandbox: true },
  });
  await win.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(`
    <!doctype html>
    <html>
      <body>
        <input id="inp" />
        <textarea id="ta"></textarea>
        <canvas id="cv" tabindex="0" width="200" height="100"></canvas>
        <script>
          window.events = [];
          for (const type of ['keydown', 'keyup']) {
            window.addEventListener(type, (e) => {
              window.events.push({
                type,
                key: e.key,
                code: e.code,
                ctrlKey: e.ctrlKey,
                altKey: e.altKey,
                shiftKey: e.shiftKey,
                metaKey: e.metaKey,
                isTrusted: e.isTrusted,
                target: e.target && e.target.id || '',
              });
            }, true);
          }
        </script>
      </body>
    </html>
  `));

  const wc = win.webContents;
  const reset = async (selector) => {
    await wc.executeJavaScript(`(() => {
      window.events = [];
      const el = document.querySelector(${JSON.stringify(selector)});
      if ('value' in el) el.value = '';
      el.focus();
    })()`);
    wc.focus();
    await wait(20);
  };
  const readState = async (selector) => wc.executeJavaScript(`({
    value: 'value' in document.querySelector(${JSON.stringify(selector)}) ? document.querySelector(${JSON.stringify(selector)}).value : null,
    events: window.events,
  })`);

  // 1. Printable & editing keys on <input>
  await reset('#inp');
  for (const k of ['a', 'A', '!', '/', '+', '-', 'Space', 'Backspace']) {
    await sendKeyPress(wc, k);
  }
  const inputState = await readState('#inp');
  console.log('INPUT:', JSON.stringify(inputState));
  assert.equal(inputState.value, 'aA!/+-', 'unexpected <input> value');
  assert.ok(inputState.events.every((e) => e.isTrusted), 'all input events must be trusted');

  // 2. Enter & newline on <textarea> (must NOT double newline)
  await reset('#ta');
  await sendKeyPress(wc, 'a');
  await sendKeyPress(wc, 'Enter');
  await sendKeyPress(wc, 'b');
  const taState = await readState('#ta');
  console.log('TEXTAREA:', JSON.stringify(taState));
  assert.equal(taState.value, 'a\nb', 'Enter must insert exactly one newline in <textarea>');

  // 3. Control+a & Meta+a must NOT insert 'a'
  await reset('#inp');
  await sendKeyPress(wc, 'x');
  await wc.executeJavaScript('window.events = [];');
  await sendKeyPress(wc, 'Control+a');
  const ctrlA = await readState('#inp');
  console.log('CTRL_A:', JSON.stringify(ctrlA));
  assert.equal(ctrlA.value, 'x', 'Control+a must not insert a');
  assert.ok(ctrlA.events.some((e) => e.type === 'keydown' && e.ctrlKey && e.key.toLowerCase() === 'a' && e.isTrusted));

  await reset('#inp');
  await sendKeyPress(wc, 'y');
  await wc.executeJavaScript('window.events = [];');
  await sendKeyPress(wc, 'Meta+a');
  const metaA = await readState('#inp');
  console.log('META_A:', JSON.stringify(metaA));
  assert.equal(metaA.value, 'y', 'Meta+a must not insert a');
  assert.ok(metaA.events.some((e) => e.type === 'keydown' && e.metaKey && e.key.toLowerCase() === 'a' && e.isTrusted));

  // 4. Navigation / special keys on <canvas>
  await reset('#cv');
  const navKeys = [
    ['Escape', 'Escape'],
    ['Tab', 'Tab'],
    ['ArrowUp', 'ArrowUp'],
    ['ArrowDown', 'ArrowDown'],
    ['ArrowLeft', 'ArrowLeft'],
    ['ArrowRight', 'ArrowRight'],
    ['Home', 'Home'],
    ['End', 'End'],
    ['PageUp', 'PageUp'],
    ['PageDown', 'PageDown'],
    ['F1', 'F1'],
    ['Space', ' '],
    ['w', 'w'],
  ];
  for (const [input, expectedDomKey] of navKeys) {
    await wc.executeJavaScript('window.events = []; document.querySelector("#cv").focus();');
    await sendKeyPress(wc, input);
    const st = await readState('#cv');
    const kd = st.events.find((e) => e.type === 'keydown');
    const ku = st.events.find((e) => e.type === 'keyup');
    assert.ok(kd && kd.isTrusted && kd.key === expectedDomKey, `keydown mismatch for ${input}: ${JSON.stringify(st.events)}`);
    assert.ok(ku && ku.isTrusted && ku.key === expectedDomKey, `keyup mismatch for ${input}: ${JSON.stringify(st.events)}`);
  }

  // 5. Held modifier across keyPress (Shift + Tab)
  await reset('#cv');
  const held = new Set(['shift']);
  wc.sendInputEvent({ type: 'keyDown', keyCode: 'Shift', modifiers: ['shift'] });
  await sendKeyPress(wc, 'Tab', [], held);
  wc.sendInputEvent({ type: 'keyUp', keyCode: 'Shift' });
  await wait(20);
  const shiftTab = await readState('#cv');
  console.log('SHIFT_TAB:', JSON.stringify(shiftTab));
  assert.ok(shiftTab.events.some((e) => e.type === 'keydown' && e.key === 'Tab' && e.shiftKey && e.isTrusted));

  // 6. keyType with mixed ASCII + CJK + newline on <textarea>
  await reset('#ta');
  await sendKeyType(wc, 'Hi 世界!\n2');
  const typedTa = await readState('#ta');
  console.log('TYPED_TA:', JSON.stringify({ value: typedTa.value, eventCount: typedTa.events.length }));
  assert.equal(typedTa.value, 'Hi 世界!\n2', 'keyType mixed text mismatch');

  // 7. keyType fires trusted keydown on <canvas>
  await reset('#cv');
  await sendKeyType(wc, 'ab');
  const typedCv = await readState('#cv');
  assert.ok(typedCv.events.some((e) => e.type === 'keydown' && e.key === 'a' && e.isTrusted));
  assert.ok(typedCv.events.some((e) => e.type === 'keydown' && e.key === 'b' && e.isTrusted));

  console.log(JSON.stringify({ ok: true }));
  win.destroy();
}

main()
  .then(() => app.quit())
  .catch((error) => {
    console.error(error && error.stack || error);
    app.exit(1);
  });
