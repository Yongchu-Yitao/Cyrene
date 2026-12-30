export function ensurePickerItems(items, current, keyOf) {
  var list = [];
  var seen = new Set();
  function add(entry) {
    var key = keyOf(entry);
    if (!key || seen.has(key)) return;
    seen.add(key);
    list.push(entry);
  }
  var raw = Array.isArray(items) ? items : [];
  var currentKey = current ? keyOf(current) : "";
  var hasCurrent = Boolean(currentKey && raw.some(function (entry) {
    return keyOf(entry) === currentKey;
  }));
  if (current && !hasCurrent) add(current);
  raw.forEach(add);
  return list;
}

export function splitPickerButtonProps(hasItems, pickerOpen, setPickerOpen) {
  if (!hasItems) {
    return {
      className: "wbc-side-agent-split-picker is-static",
      "aria-expanded": undefined,
      "aria-haspopup": undefined,
      onClick: undefined,
    };
  }
  return {
    className: "wbc-side-agent-split-picker",
    "aria-expanded": pickerOpen,
    "aria-haspopup": "listbox",
    onClick: function () { setPickerOpen(function (open) { return !open; }); },
  };
}

export function canShowInlineBrowserPicker(hasNativeTabPicker, pickerOpen, tabs) {
  return Boolean(!hasNativeTabPicker && pickerOpen && Array.isArray(tabs) && tabs.length > 0);
}
