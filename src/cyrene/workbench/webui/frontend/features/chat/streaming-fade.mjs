var WBC_LIVE_FADE_MAX_CHARACTERS = 2048;
var WBC_LIVE_FADE_DURATION_MS = 520;
var _wbcTrackedFadeSpans = typeof WeakMap === "function" ? new WeakMap() : null;

function wbcClearStreamingFades(body) {
  if (!body || typeof document === "undefined") return;
  var tracked = _wbcTrackedFadeSpans ? _wbcTrackedFadeSpans.get(body) : null;
  if (_wbcTrackedFadeSpans) _wbcTrackedFadeSpans.delete(body);
  var spans = (tracked && tracked.length)
    ? tracked
    : Array.from(body.querySelectorAll(".wbc-stream-fade"));
  if (!spans.length) return;
  var touchedParents = new Set();
  for (var i = 0; i < spans.length; i++) {
    var existingFade = spans[i];
    var parent = existingFade && existingFade.parentNode;
    if (!parent) continue;
    while (existingFade.firstChild) parent.insertBefore(existingFade.firstChild, existingFade);
    parent.removeChild(existingFade);
    touchedParents.add(parent);
  }
  touchedParents.forEach(function (parent) { parent.normalize(); });
}

// Preserve each arriving batch's clock across Markdown DOM replacements.
// Negative animation delays resume the same fade instead of restarting it.
function wbcStreamingFadeRanges(ranges, length, addedCharacterCount, now) {
  var earliest = Math.max(0, length - WBC_LIVE_FADE_MAX_CHARACTERS);
  var pending = addedCharacterCount < 0 ? [] : (ranges || []).filter(function (range) {
    return now - range.at < WBC_LIVE_FADE_DURATION_MS && range.end > earliest && range.end <= length;
  });
  if (addedCharacterCount > 0) pending.push({
    start: Math.max(earliest, length - addedCharacterCount), end: length, at: now,
  });
  return pending;
}

function wbcFadeInStreamingTail(body, addedCharacterCount, state) {
  if (!body || typeof document === "undefined") return;
  var current = state || { ranges: [] };
  var knownLength = typeof current.knownLength === "number" ? current.knownLength : null;
  if ("knownLength" in current) current.knownLength = null;
  if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    current.ranges = [];
    if (_wbcTrackedFadeSpans) _wbcTrackedFadeSpans.delete(body);
    return;
  }
  var now = performance.now();
  var length = knownLength !== null ? knownLength : String(body.textContent || "").length;
  current.ranges = wbcStreamingFadeRanges(current.ranges, length, addedCharacterCount, now);
  if (!current.ranges.length) return;
  var earliest = Math.max(0, length - WBC_LIVE_FADE_MAX_CHARACTERS, current.ranges[0].start);
  var walker = document.createTreeWalker(body, 4);
  var textNodes = [];
  var cursor = length;
  var node = walker.lastChild();
  // Include whitespace in offsets so inline markup and code retain their exact
  // text. Collect before wrapping to avoid revisiting the inserted spans.
  while (node && cursor > earliest) {
    var value = String(node.nodeValue || "");
    textNodes.push({ node: node, start: cursor - value.length, end: cursor });
    cursor -= value.length;
    node = walker.previousNode();
  }
  var createdSpans = [];
  textNodes.forEach(function (item) {
    for (var index = current.ranges.length - 1; index >= 0; index -= 1) {
      var range = current.ranges[index];
      var start = Math.max(item.start, range.start, earliest);
      var end = Math.min(item.end, range.end);
      if (end <= start) continue;
      var textNode = item.node;
      var fragment = textNode.splitText(start - item.start);
      fragment.splitText(end - start);
      var fade = document.createElement("span");
      fade.className = "wbc-stream-fade";
      fade.style.animationDuration = WBC_LIVE_FADE_DURATION_MS + "ms";
      fade.style.animationDelay = -Math.max(0, now - range.at) + "ms";
      fragment.parentNode.insertBefore(fade, fragment);
      fade.appendChild(fragment);
      createdSpans.push(fade);
    }
  });
  if (_wbcTrackedFadeSpans && createdSpans.length) _wbcTrackedFadeSpans.set(body, createdSpans);
}

export { wbcClearStreamingFades, wbcFadeInStreamingTail, wbcStreamingFadeRanges }
