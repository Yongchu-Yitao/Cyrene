'use strict';

const assert = require('node:assert/strict');
const test = require('node:test');
const {
  normalizeModifier,
  parseKeySpec,
  shouldSendCharEvent,
  buildBrowserFocusTargetScript,
} = require('./browser-keyboard');

test('normalizeModifier maps aliases and platform-specific ControlOrMeta', () => {
  assert.equal(normalizeModifier('ctrl', 'linux'), 'control');
  assert.equal(normalizeModifier('Control', 'darwin'), 'control');
  assert.equal(normalizeModifier('shift', 'linux'), 'shift');
  assert.equal(normalizeModifier('Option', 'darwin'), 'alt');
  assert.equal(normalizeModifier('opt', 'win32'), 'alt');
  assert.equal(normalizeModifier('Cmd', 'darwin'), 'meta');
  assert.equal(normalizeModifier('Command', 'darwin'), 'meta');
  assert.equal(normalizeModifier('super', 'linux'), 'meta');
  assert.equal(normalizeModifier('ControlOrMeta', 'darwin'), 'meta');
  assert.equal(normalizeModifier('ControlOrMeta', 'linux'), 'control');
  assert.equal(normalizeModifier('CmdOrCtrl', 'win32'), 'control');
  assert.equal(normalizeModifier('bogus', 'linux'), null);
});

test('parseKeySpec handles named keys and aliases', () => {
  const cases = [
    ['Enter', { electronKeyCode: 'Return', domKey: 'Enter', charKeyCode: '\r', display: 'Enter' }],
    ['return', { electronKeyCode: 'Return', domKey: 'Enter', charKeyCode: '\r', display: 'Enter' }],
    ['Escape', { electronKeyCode: 'Escape', domKey: 'Escape', charKeyCode: '', display: 'Escape' }],
    ['esc', { electronKeyCode: 'Escape', domKey: 'Escape', charKeyCode: '', display: 'Escape' }],
    ['Tab', { electronKeyCode: 'Tab', domKey: 'Tab', charKeyCode: '', display: 'Tab' }],
    ['Backspace', { electronKeyCode: 'Backspace', domKey: 'Backspace', charKeyCode: '', display: 'Backspace' }],
    ['Delete', { electronKeyCode: 'Delete', domKey: 'Delete', charKeyCode: '', display: 'Delete' }],
    ['del', { electronKeyCode: 'Delete', domKey: 'Delete', charKeyCode: '', display: 'Delete' }],
    ['ins', { electronKeyCode: 'Insert', domKey: 'Insert', charKeyCode: '', display: 'Insert' }],
    ['Space', { electronKeyCode: 'Space', domKey: ' ', charKeyCode: ' ', display: 'Space' }],
    [' ', { electronKeyCode: 'Space', domKey: ' ', charKeyCode: ' ', display: 'Space' }],
    ['ArrowUp', { electronKeyCode: 'Up', domKey: 'ArrowUp', charKeyCode: '', display: 'ArrowUp' }],
    ['Up', { electronKeyCode: 'Up', domKey: 'ArrowUp', charKeyCode: '', display: 'ArrowUp' }],
    ['ArrowDown', { electronKeyCode: 'Down', domKey: 'ArrowDown', charKeyCode: '', display: 'ArrowDown' }],
    ['ArrowLeft', { electronKeyCode: 'Left', domKey: 'ArrowLeft', charKeyCode: '', display: 'ArrowLeft' }],
    ['ArrowRight', { electronKeyCode: 'Right', domKey: 'ArrowRight', charKeyCode: '', display: 'ArrowRight' }],
    ['Home', { electronKeyCode: 'Home', domKey: 'Home', charKeyCode: '', display: 'Home' }],
    ['End', { electronKeyCode: 'End', domKey: 'End', charKeyCode: '', display: 'End' }],
    ['PgUp', { electronKeyCode: 'PageUp', domKey: 'PageUp', charKeyCode: '', display: 'PageUp' }],
    ['PgDown', { electronKeyCode: 'PageDown', domKey: 'PageDown', charKeyCode: '', display: 'PageDown' }],
    ['F1', { electronKeyCode: 'F1', domKey: 'F1', charKeyCode: '', display: 'F1' }],
    ['f24', { electronKeyCode: 'F24', domKey: 'F24', charKeyCode: '', display: 'F24' }],
  ];
  for (const [input, expected] of cases) {
    const parsed = parseKeySpec(input);
    assert.equal(parsed.ok, true, `expected ok for ${input}`);
    for (const [k, v] of Object.entries(expected)) {
      assert.equal(parsed[k], v, `${input}.${k}`);
    }
  }
});

test('parseKeySpec handles chords, literal plus, ordering, and deduplication', () => {
  const ctrlA = parseKeySpec('Control+a');
  assert.equal(ctrlA.ok, true);
  assert.deepEqual(ctrlA.modifiers, ['control']);
  assert.equal(ctrlA.domKey, 'a');
  assert.equal(ctrlA.display, 'Control+a');

  const shiftTab = parseKeySpec('Shift+Tab');
  assert.equal(shiftTab.ok, true);
  assert.deepEqual(shiftTab.modifiers, ['shift']);
  assert.equal(shiftTab.electronKeyCode, 'Tab');
  assert.equal(shiftTab.display, 'Shift+Tab');

  const deduped = parseKeySpec('shift+ctrl+Shift+z', ['control', 'alt']);
  assert.equal(deduped.ok, true);
  assert.deepEqual(deduped.modifiers, ['control', 'alt', 'shift']);
  assert.equal(deduped.display, 'Control+Alt+Shift+z');

  const plus = parseKeySpec('+');
  assert.equal(plus.ok, true);
  assert.equal(plus.domKey, '+');
  assert.deepEqual(plus.modifiers, []);
  assert.equal(plus.impliedShift, true);

  const ctrlPlus = parseKeySpec('Control++');
  assert.equal(ctrlPlus.ok, true);
  assert.equal(ctrlPlus.domKey, '+');
  assert.deepEqual(ctrlPlus.modifiers, ['control']);
  assert.equal(ctrlPlus.display, 'Control++');

  const cmdOrCtrl = parseKeySpec('ControlOrMeta+k', [], { platform: 'darwin' });
  assert.equal(cmdOrCtrl.ok, true);
  assert.deepEqual(cmdOrCtrl.modifiers, ['meta']);
  assert.equal(cmdOrCtrl.display, 'Meta+k');

  const cmdKey = parseKeySpec('Command', [], { allowChord: false });
  assert.equal(cmdKey.ok, true);
  assert.equal(cmdKey.modifierName, 'meta');
  assert.equal(cmdKey.electronKeyCode, 'Meta');
});

test('parseKeySpec classifies ASCII, shifted ASCII, and Unicode/emoji code points', () => {
  const lower = parseKeySpec('a');
  assert.equal(lower.ok, true);
  assert.equal(lower.impliedShift, false);
  assert.equal(lower.isUnicodeChar, false);

  const upper = parseKeySpec('A');
  assert.equal(upper.ok, true);
  assert.equal(upper.impliedShift, true);
  assert.equal(upper.isUnicodeChar, false);

  const bang = parseKeySpec('!');
  assert.equal(bang.ok, true);
  assert.equal(bang.impliedShift, true);

  const cjk = parseKeySpec('中');
  assert.equal(cjk.ok, true);
  assert.equal(cjk.isUnicodeChar, true);
  assert.equal(cjk.charKeyCode, '中');

  const emoji = parseKeySpec('🚀');
  assert.equal(emoji.ok, true);
  assert.equal(emoji.isUnicodeChar, true);
  assert.equal(emoji.charKeyCode, '🚀');
});

test('shouldSendCharEvent suppresses char for Ctrl/Alt/Meta and Unicode', () => {
  const letter = parseKeySpec('a');
  assert.equal(shouldSendCharEvent(letter, []), true);
  assert.equal(shouldSendCharEvent(letter, ['shift']), true);
  assert.equal(shouldSendCharEvent(letter, ['control']), false);
  assert.equal(shouldSendCharEvent(letter, ['alt']), false);
  assert.equal(shouldSendCharEvent(letter, ['meta']), false);

  const esc = parseKeySpec('Escape');
  assert.equal(shouldSendCharEvent(esc, []), false);

  const cjk = parseKeySpec('中');
  assert.equal(shouldSendCharEvent(cjk, []), false);
});

test('parseKeySpec rejects invalid keys, modifiers, and chords when disallowed', () => {
  for (const bad of ['', '   ', 'Control+', '+a', 'Control+++', 'UnknownKey', 'F25', 'Foo+a', 42]) {
    const res = parseKeySpec(bad);
    assert.equal(res.ok, false, `expected failure for ${String(bad)}`);
    assert.equal(res.code, 'INVALID_KEY');
  }

  const badMod = parseKeySpec('a', ['hyper']);
  assert.equal(badMod.ok, false);
  assert.equal(badMod.code, 'INVALID_KEY');

  const chordDisallowed = parseKeySpec('Control+a', [], { allowChord: false });
  assert.equal(chordDisallowed.ok, false);
  assert.equal(chordDisallowed.code, 'INVALID_KEY');

  const extraModDisallowed = parseKeySpec('a', ['shift'], { allowChord: false });
  assert.equal(extraModDisallowed.ok, false);
  assert.equal(extraModDisallowed.code, 'INVALID_KEY');
});

test('buildBrowserFocusTargetScript serializes self-contained focus script', () => {
  const script = buildBrowserFocusTargetScript('function find(){ return { ok: true }; }', { ref: 'e3' });
  assert.match(script, /"e3"/);
  assert.match(script, /scrollIntoView/);
  assert.match(script, /preventScroll/);
});
