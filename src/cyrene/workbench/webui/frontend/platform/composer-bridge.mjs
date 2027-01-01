// Lightweight bridge connecting the active chat composer draft to
// CyrenePluginSDK (sdk.composer) and sandboxed PluginView v2 (composer.*).

// Keep the most recently focused instance first. A split can be mounted
// without receiving focus, or closed while another composer is still alive.
var handles = [];

function registerComposerBridge(handle, element) {
  function activate() {
    handles = [handle].concat(handles.filter(function (item) { return item !== handle; }));
  }
  handles.push(handle);
  if (element) {
    element.addEventListener("focusin", activate);
    element.addEventListener("pointerdown", activate, true);
    if (element.contains(element.ownerDocument.activeElement)) activate();
  }
  return function unregister() {
    handles = handles.filter(function (item) { return item !== handle; });
    if (element) {
      element.removeEventListener("focusin", activate);
      element.removeEventListener("pointerdown", activate, true);
    }
  };
}

function composerTarget(scope) {
  return handles.find(function (handle) {
    return (!scope || !scope.projectId || scope.projectId === handle.projectId)
      && (!scope || !scope.chatId || scope.chatId === handle.chatId)
      && (!scope || !scope.composerElement || scope.composerElement === handle.element);
  });
}

function getComposerDraft(scope) {
  var activeHandle = composerTarget(scope);
  return activeHandle && typeof activeHandle.getDraft === "function"
    ? String(activeHandle.getDraft() || "")
    : "";
}

function setComposerDraft(text, scope) {
  var activeHandle = composerTarget(scope);
  var value = String(text == null ? "" : text).slice(0, 64 * 1024);
  if (activeHandle && typeof activeHandle.setDraft === "function") {
    activeHandle.setDraft(value);
    return true;
  }
  return false;
}

function insertComposerText(text, scope) {
  var activeHandle = composerTarget(scope);
  var value = String(text || "").slice(0, 32 * 1024);
  if (!value) return false;
  if (activeHandle && typeof activeHandle.insertText === "function") {
    activeHandle.insertText(value);
    return true;
  }
  return false;
}

function formatComposerChip(chip) {
  if (typeof chip === "string") return chip.trim();
  if (!chip || typeof chip !== "object") return "";
  var explicit = String(chip.text || chip.insertText || chip.insert_text || "").trim();
  if (explicit) return explicit;
  var label = String(chip.label || chip.title || "").trim();
  return label ? ("[" + label.slice(0, 80) + "]") : "";
}

function attachComposerChip(chip) {
  var token = formatComposerChip(chip);
  return token ? insertComposerText(token) : false;
}

function focusComposer(scope) {
  var activeHandle = composerTarget(scope);
  if (activeHandle && typeof activeHandle.focus === "function") {
    activeHandle.focus();
    return true;
  }
  return false;
}

export {
  attachComposerChip,
  composerTarget,
  focusComposer,
  formatComposerChip,
  getComposerDraft,
  insertComposerText,
  registerComposerBridge,
  setComposerDraft,
}
