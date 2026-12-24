'use strict';

const CANONICAL_MODIFIER_ORDER = ['control', 'alt', 'shift', 'meta'];

const MODIFIER_ALIASES = Object.freeze({
  shift: 'shift',
  control: 'control',
  ctrl: 'control',
  alt: 'alt',
  option: 'alt',
  opt: 'alt',
  meta: 'meta',
  command: 'meta',
  cmd: 'meta',
  super: 'meta',
});

const MODIFIER_KEY_MAP = Object.freeze({
  shift: { electronKeyCode: 'Shift', domKey: 'Shift', modifierName: 'shift' },
  shiftleft: { electronKeyCode: 'Shift', domKey: 'Shift', modifierName: 'shift' },
  shiftright: { electronKeyCode: 'Shift', domKey: 'Shift', modifierName: 'shift' },
  control: { electronKeyCode: 'Control', domKey: 'Control', modifierName: 'control' },
  ctrl: { electronKeyCode: 'Control', domKey: 'Control', modifierName: 'control' },
  controlleft: { electronKeyCode: 'Control', domKey: 'Control', modifierName: 'control' },
  controlright: { electronKeyCode: 'Control', domKey: 'Control', modifierName: 'control' },
  alt: { electronKeyCode: 'Alt', domKey: 'Alt', modifierName: 'alt' },
  option: { electronKeyCode: 'Alt', domKey: 'Alt', modifierName: 'alt' },
  opt: { electronKeyCode: 'Alt', domKey: 'Alt', modifierName: 'alt' },
  altleft: { electronKeyCode: 'Alt', domKey: 'Alt', modifierName: 'alt' },
  altright: { electronKeyCode: 'Alt', domKey: 'Alt', modifierName: 'alt' },
  meta: { electronKeyCode: 'Meta', domKey: 'Meta', modifierName: 'meta' },
  command: { electronKeyCode: 'Meta', domKey: 'Meta', modifierName: 'meta' },
  cmd: { electronKeyCode: 'Meta', domKey: 'Meta', modifierName: 'meta' },
  super: { electronKeyCode: 'Meta', domKey: 'Meta', modifierName: 'meta' },
  metaleft: { electronKeyCode: 'Meta', domKey: 'Meta', modifierName: 'meta' },
  metaright: { electronKeyCode: 'Meta', domKey: 'Meta', modifierName: 'meta' },
});

const NAMED_KEY_MAP = Object.freeze({
  enter: { electronKeyCode: 'Return', domKey: 'Enter', charKeyCode: '\r', display: 'Enter' },
  return: { electronKeyCode: 'Return', domKey: 'Enter', charKeyCode: '\r', display: 'Enter' },
  escape: { electronKeyCode: 'Escape', domKey: 'Escape', charKeyCode: '', display: 'Escape' },
  esc: { electronKeyCode: 'Escape', domKey: 'Escape', charKeyCode: '', display: 'Escape' },
  tab: { electronKeyCode: 'Tab', domKey: 'Tab', charKeyCode: '', display: 'Tab' },
  backspace: { electronKeyCode: 'Backspace', domKey: 'Backspace', charKeyCode: '', display: 'Backspace' },
  delete: { electronKeyCode: 'Delete', domKey: 'Delete', charKeyCode: '', display: 'Delete' },
  del: { electronKeyCode: 'Delete', domKey: 'Delete', charKeyCode: '', display: 'Delete' },
  insert: { electronKeyCode: 'Insert', domKey: 'Insert', charKeyCode: '', display: 'Insert' },
  ins: { electronKeyCode: 'Insert', domKey: 'Insert', charKeyCode: '', display: 'Insert' },
  space: { electronKeyCode: 'Space', domKey: ' ', charKeyCode: ' ', display: 'Space' },
  spacebar: { electronKeyCode: 'Space', domKey: ' ', charKeyCode: ' ', display: 'Space' },
  arrowup: { electronKeyCode: 'Up', domKey: 'ArrowUp', charKeyCode: '', display: 'ArrowUp' },
  up: { electronKeyCode: 'Up', domKey: 'ArrowUp', charKeyCode: '', display: 'ArrowUp' },
  arrowdown: { electronKeyCode: 'Down', domKey: 'ArrowDown', charKeyCode: '', display: 'ArrowDown' },
  down: { electronKeyCode: 'Down', domKey: 'ArrowDown', charKeyCode: '', display: 'ArrowDown' },
  arrowleft: { electronKeyCode: 'Left', domKey: 'ArrowLeft', charKeyCode: '', display: 'ArrowLeft' },
  left: { electronKeyCode: 'Left', domKey: 'ArrowLeft', charKeyCode: '', display: 'ArrowLeft' },
  arrowright: { electronKeyCode: 'Right', domKey: 'ArrowRight', charKeyCode: '', display: 'ArrowRight' },
  right: { electronKeyCode: 'Right', domKey: 'ArrowRight', charKeyCode: '', display: 'ArrowRight' },
  home: { electronKeyCode: 'Home', domKey: 'Home', charKeyCode: '', display: 'Home' },
  end: { electronKeyCode: 'End', domKey: 'End', charKeyCode: '', display: 'End' },
  pageup: { electronKeyCode: 'PageUp', domKey: 'PageUp', charKeyCode: '', display: 'PageUp' },
  pgup: { electronKeyCode: 'PageUp', domKey: 'PageUp', charKeyCode: '', display: 'PageUp' },
  pagedown: { electronKeyCode: 'PageDown', domKey: 'PageDown', charKeyCode: '', display: 'PageDown' },
  pgdown: { electronKeyCode: 'PageDown', domKey: 'PageDown', charKeyCode: '', display: 'PageDown' },
  plus: { electronKeyCode: 'Plus', domKey: '+', charKeyCode: '+', impliedShift: true, display: '+' },
  minus: { electronKeyCode: '-', domKey: '-', charKeyCode: '-', impliedShift: false, display: '-' },
});

const DISPLAY_MODIFIER_MAP = Object.freeze({
  control: 'Control',
  alt: 'Alt',
  shift: 'Shift',
  meta: 'Meta',
});

const SHIFTED_ASCII_RE = /[A-Z~!@#$%^&*()_+{}|:"<>?]/;
const FUNCTION_KEY_RE = /^f([1-9]|1[0-9]|2[0-4])$/i;

function normalizeModifier(name, platform = process.platform) {
  if (typeof name !== 'string') return null;
  const key = name.trim().toLowerCase();
  if (!key) return null;
  if (key === 'controlormeta' || key === 'cmdorctrl') {
    return platform === 'darwin' ? 'meta' : 'control';
  }
  return Object.prototype.hasOwnProperty.call(MODIFIER_ALIASES, key)
    ? MODIFIER_ALIASES[key]
    : null;
}

function sortModifiers(modifierSet) {
  return CANONICAL_MODIFIER_ORDER.filter((mod) => modifierSet.has(mod));
}

function invalidKey(error) {
  return { ok: false, code: 'INVALID_KEY', error };
}

function splitKeyChord(rawKey) {
  if (rawKey === ' ') return { ok: true, modifierTokens: [], keyToken: ' ' };
  if (rawKey === '+') return { ok: true, modifierTokens: [], keyToken: '+' };
  const trimmed = rawKey.trim();
  if (!trimmed) return invalidKey('Key must not be empty.');
  if (trimmed === '+') return { ok: true, modifierTokens: [], keyToken: '+' };

  let keyToken = '';
  let prefix = trimmed;
  if (trimmed.endsWith('++')) {
    keyToken = '+';
    prefix = trimmed.slice(0, -2);
    if (!prefix) return invalidKey('Invalid key chord.');
    if (prefix.endsWith('+')) return invalidKey('Invalid key chord.');
  } else {
    const parts = trimmed.split('+');
    if (parts.some((part) => !part.trim())) {
      return invalidKey('Invalid key chord: empty key segment.');
    }
    if (parts.length === 1) {
      return { ok: true, modifierTokens: [], keyToken: parts[0].trim() };
    }
    keyToken = parts.pop().trim();
    return {
      ok: true,
      modifierTokens: parts.map((part) => part.trim()),
      keyToken,
    };
  }

  const prefixParts = prefix.split('+');
  if (prefixParts.some((part) => !part.trim())) {
    return invalidKey('Invalid key chord: empty modifier segment.');
  }
  return {
    ok: true,
    modifierTokens: prefixParts.map((part) => part.trim()),
    keyToken,
  };
}

function resolveKeyToken(token, platform = process.platform) {
  if (token === ' ') {
    return {
      electronKeyCode: 'Space',
      domKey: ' ',
      charKeyCode: ' ',
      modifierName: '',
      isUnicodeChar: false,
      impliedShift: false,
      display: 'Space',
    };
  }
  if (token === '+') {
    return {
      electronKeyCode: 'Plus',
      domKey: '+',
      charKeyCode: '+',
      modifierName: '',
      isUnicodeChar: false,
      impliedShift: true,
      display: '+',
    };
  }

  const lower = token.toLowerCase();
  if (lower === 'controlormeta' || lower === 'cmdorctrl') {
    const resolved = platform === 'darwin' ? 'meta' : 'control';
    const info = MODIFIER_KEY_MAP[resolved];
    return {
      electronKeyCode: info.electronKeyCode,
      domKey: info.domKey,
      charKeyCode: '',
      modifierName: info.modifierName,
      isUnicodeChar: false,
      impliedShift: false,
      display: info.domKey,
    };
  }

  if (Object.prototype.hasOwnProperty.call(MODIFIER_KEY_MAP, lower)) {
    const info = MODIFIER_KEY_MAP[lower];
    return {
      electronKeyCode: info.electronKeyCode,
      domKey: info.domKey,
      charKeyCode: '',
      modifierName: info.modifierName,
      isUnicodeChar: false,
      impliedShift: false,
      display: info.domKey,
    };
  }

  if (Object.prototype.hasOwnProperty.call(NAMED_KEY_MAP, lower)) {
    const info = NAMED_KEY_MAP[lower];
    return {
      electronKeyCode: info.electronKeyCode,
      domKey: info.domKey,
      charKeyCode: info.charKeyCode,
      modifierName: '',
      isUnicodeChar: false,
      impliedShift: Boolean(info.impliedShift),
      display: info.display,
    };
  }

  const fnMatch = FUNCTION_KEY_RE.exec(token);
  if (fnMatch) {
    const fnKey = `F${fnMatch[1]}`;
    return {
      electronKeyCode: fnKey,
      domKey: fnKey,
      charKeyCode: '',
      modifierName: '',
      isUnicodeChar: false,
      impliedShift: false,
      display: fnKey,
    };
  }

  const chars = Array.from(token);
  if (chars.length === 1) {
    const ch = chars[0];
    const codePoint = ch.codePointAt(0);
    if (codePoint >= 0x21 && codePoint <= 0x7e) {
      return {
        electronKeyCode: ch,
        domKey: ch,
        charKeyCode: ch,
        modifierName: '',
        isUnicodeChar: false,
        impliedShift: SHIFTED_ASCII_RE.test(ch),
        display: ch,
      };
    }
    if (codePoint > 0x7e) {
      return {
        electronKeyCode: '',
        domKey: ch,
        charKeyCode: ch,
        modifierName: '',
        isUnicodeChar: true,
        impliedShift: false,
        display: ch,
      };
    }
  }

  return null;
}

function parseKeySpec(
  rawKey,
  extraModifiers = [],
  { allowChord = true, platform = process.platform } = {},
) {
  if (typeof rawKey !== 'string' || rawKey.length === 0) {
    return invalidKey('Key must be a non-empty string.');
  }
  const split = splitKeyChord(rawKey);
  if (!split.ok) return split;

  const extra = Array.isArray(extraModifiers) ? extraModifiers : [];
  if (!allowChord && (split.modifierTokens.length > 0 || extra.length > 0)) {
    return invalidKey('Chords and modifiers are not supported for this keyboard operation.');
  }

  const modifierSet = new Set();
  for (const token of [...split.modifierTokens, ...extra]) {
    const normalized = normalizeModifier(token, platform);
    if (!normalized) {
      return invalidKey(`Unknown keyboard modifier: ${String(token)}`);
    }
    modifierSet.add(normalized);
  }

  const keyInfo = resolveKeyToken(split.keyToken, platform);
  if (!keyInfo) {
    return invalidKey(`Unsupported keyboard key: ${split.keyToken}`);
  }

  const modifiers = sortModifiers(modifierSet);
  const displayParts = modifiers.map((mod) => DISPLAY_MODIFIER_MAP[mod]);
  displayParts.push(keyInfo.display);

  return {
    ok: true,
    ...keyInfo,
    modifiers,
    display: displayParts.join('+'),
  };
}

function shouldSendCharEvent(spec, effectiveModifiers = []) {
  if (!spec || !spec.charKeyCode || spec.isUnicodeChar) return false;
  const mods = Array.isArray(effectiveModifiers) ? effectiveModifiers : [];
  return !mods.some((mod) => mod === 'control' || mod === 'ctrl' || mod === 'alt' || mod === 'meta' || mod === 'command' || mod === 'cmd');
}

/**
 * Runs inside the inspected page. Keep self-contained: main.js serializes
 * it with Function#toString before passing it to executeJavaScript.
 */
function browserFocusTargetInPage(refArg, findTarget, resolveElement = null) {
  const value = String(refArg || '');
  let info;
  try {
    info = findTarget('ref', value, false, true);
  } catch (error) {
    return {
      ok: false,
      code: 'TARGET_CHECK_FAILED',
      error: 'Element lookup failed: ' + String((error && error.message) || error),
    };
  }
  if (!info || !info.ok) {
    return {
      ok: false,
      code: 'TARGET_NOT_FOUND',
      error: 'Element ' + ((info && info.error) || 'not found'),
    };
  }

  let element = null;
  try {
    if (typeof resolveElement === 'function') {
      element = resolveElement('ref', value);
    } else {
      const normalized = value.replace(/^e/i, '').replace(/"/g, '\\"');
      element = document.querySelector('[data-cyrene-ref="' + normalized + '"]');
    }
  } catch (error) {
    return {
      ok: false,
      code: 'TARGET_CHECK_FAILED',
      error: 'Element lookup failed: ' + String((error && error.message) || error),
    };
  }
  if (!element) {
    return { ok: false, code: 'TARGET_NOT_FOUND', error: 'Element not found' };
  }

  try {
    if (typeof element.scrollIntoView === 'function') {
      element.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    }
  } catch (_) {}

  try {
    if (typeof element.focus === 'function') {
      element.focus({ preventScroll: true });
    }
  } catch (_) {
    try {
      element.focus();
    } catch (_) {}
  }

  const tag = String(element.tagName || '').toLowerCase();
  return {
    ok: true,
    box: info.box,
    tag,
    focused: document.activeElement === element,
  };
}

function buildBrowserFocusTargetScript(findTargetScript, { ref = '' } = {}) {
  return `(${browserFocusTargetInPage.toString()})(${
    JSON.stringify(String(ref || ''))
  }, ${String(findTargetScript || '')})`;
}

function buildBrowserDeepFocusTargetScript(
  findTargetScript,
  resolveElementScript,
  { ref = '', includeLightDom = false } = {},
) {
  const deepFind = `((modeArg, valueArg, exactArg, visibleOnlyArg) => (${
    String(findTargetScript || '')
  })(modeArg, valueArg, exactArg, visibleOnlyArg, ${includeLightDom === true ? 'true' : 'false'}))`;
  const deepResolve = `((modeArg, valueArg) => (${
    String(resolveElementScript || '')
  })(modeArg, valueArg, ${includeLightDom === true ? 'true' : 'false'}))`;
  return `(${browserFocusTargetInPage.toString()})(${
    JSON.stringify(String(ref || ''))
  }, ${deepFind}, ${deepResolve})`;
}

module.exports = {
  CANONICAL_MODIFIER_ORDER,
  normalizeModifier,
  parseKeySpec,
  shouldSendCharEvent,
  browserFocusTargetInPage,
  buildBrowserFocusTargetScript,
  buildBrowserDeepFocusTargetScript,
};
