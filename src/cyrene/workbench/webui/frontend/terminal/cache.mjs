export var TERMINAL_CACHE_LIMIT = 2;
export var TERMINAL_IDLE_UNMOUNT_MS = 120000;

export function touchCachedTerminalIds(current, activeTerminalId) {
  if (!activeTerminalId) return current;
  var idx = current.indexOf(activeTerminalId);
  var next = idx < 0
    ? current.concat(activeTerminalId)
    : (idx === current.length - 1
      ? current
      : current.filter(function (item) { return item !== activeTerminalId; }).concat(activeTerminalId));
  return next.length > TERMINAL_CACHE_LIMIT ? next.slice(-TERMINAL_CACHE_LIMIT) : next;
}

export function scheduleIdleTerminalPrune(cachedRef, activeTerminalId, onPruned) {
  if (cachedRef.current.every(function (id) { return id === activeTerminalId; })) return undefined;
  var timer = window.setTimeout(function () {
    var next = activeTerminalId
      ? cachedRef.current.filter(function (id) { return id === activeTerminalId; })
      : [];
    if (next.length !== cachedRef.current.length) {
      cachedRef.current = next;
      onPruned();
    }
  }, TERMINAL_IDLE_UNMOUNT_MS);
  return function () { window.clearTimeout(timer); };
}
