// Drill-down swaps between pane cards, e.g. a Boost sub-task conversation
// opened from the command-group pane on the right:
//   [main | boost]  ->  [boost | sub-task]
// Cards that only exist before the swap slide out towards their own side,
// cards that only exist afterwards slide in from their side, and cards in both
// states travel between their two rectangles. Closing replays the same rules
// on the restored layout, so it is the literal reverse. The old snapshot is
// whatever is on screen, which keeps a drag-to-close continuous: it starts
// from the collapse preview the divider gesture has already animated.

var STAGE_NAME = "wbc-pane-stage";
var ROOT_CLASS = "wbc-pane-swap-transition";

function wbcPaneSwapSupported() {
  return !!(document.startViewTransition
    && window.ReactDOM && typeof window.ReactDOM.flushSync === "function"
    && !(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches));
}

function wbcPaneSwapName(cardId) {
  return "wbc-pane-card-" + String(cardId).replace(/[^a-zA-Z0-9_-]/g, "-");
}

// Collapsed (drag-closed) or faded cards are already gone visually; leaving
// them unnamed keeps them out of the transition instead of reappearing. Only
// the source state is filtered: destination columns may still be fading back
// in from a drag-close preview when they are captured.
function wbcPaneSwapVisible(card) {
  var rect = card.getBoundingClientRect();
  if (rect.width < 2 || rect.height < 2) return false;
  var column = card.closest(".wbc-pane-column") || card;
  var style = getComputedStyle(column);
  return style.visibility !== "hidden" && Number(style.opacity) > 0.05;
}

function wbcTagPaneSwap(layout, previousWidths) {
  var tagged = [];
  var widths = {};
  if (!layout) return { tagged: tagged, widths: widths };
  layout.style.viewTransitionName = STAGE_NAME;
  tagged.push(layout);
  layout.querySelectorAll(".wbc-pane-card[data-pane-card-id]").forEach(function (card) {
    var id = card.getAttribute("data-pane-card-id");
    if (!id || (!previousWidths && !wbcPaneSwapVisible(card))) return;
    var side = card.closest(".wbc-pane-column.left") ? "left" : "right";
    var width = card.getBoundingClientRect().width;
    var classes = "wbc-pane-vt wbc-pane-vt-" + side;
    // A card travelling between columns keeps only its wider snapshot on
    // screen (clipped by the moving rectangle) so two differently wrapped
    // layouts never overlap. The group takes its classes from the new element.
    if (previousWidths && previousWidths[id]) {
      classes += width >= previousWidths[id] ? " wbc-pane-vt-grow" : " wbc-pane-vt-shrink";
    }
    widths[id] = width;
    card.style.viewTransitionName = wbcPaneSwapName(id);
    card.style.viewTransitionClass = classes;
    tagged.push(card);
  });
  return { tagged: tagged, widths: widths };
}

function wbcUntagPaneSwap(tagged) {
  tagged.forEach(function (element) {
    element.style.viewTransitionName = "";
    element.style.viewTransitionClass = "";
  });
}

export function runPaneSwapTransition(root, commit) {
  var layout = root && root.querySelector(".wbc-pane-layout");
  if (!layout || !wbcPaneSwapSupported()) return commit();
  var previousCards = new Set(layout.querySelectorAll(".wbc-pane-card"));
  var previous = wbcTagPaneSwap(layout);
  var tagged = previous.tagged;
  var html = document.documentElement;
  html.classList.add(ROOT_CLASS);
  function cleanup() {
    wbcUntagPaneSwap(tagged);
    tagged = [];
    html.classList.remove(ROOT_CLASS);
  }
  try {
    var transition = document.startViewTransition(function () {
      wbcUntagPaneSwap(tagged);
      window.ReactDOM.flushSync(commit);
      var nextLayout = root.querySelector(".wbc-pane-layout");
      if (!nextLayout) { tagged = []; return; }
      // A drag-close keeps its collapsed preview until a later frame; the
      // destination snapshot must show the restored tracks instead.
      nextLayout.removeAttribute("data-resize-collapsed");
      nextLayout.querySelectorAll(".wbc-pane-card").forEach(function (card) {
        // The transition already carries the entrance; the card's own settle
        // keyframes would play inside the live snapshot a second time.
        if (!previousCards.has(card)) card.style.animation = "none";
      });
      tagged = wbcTagPaneSwap(nextLayout, previous.widths).tagged;
    });
    Promise.resolve(transition.finished).catch(function () {}).then(cleanup);
    return transition.updateCallbackDone;
  } catch (error) {
    cleanup();
    return commit();
  }
}
