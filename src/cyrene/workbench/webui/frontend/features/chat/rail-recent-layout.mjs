// Continuous adaptive viewport planning for the left chat rail.
// Renders a buffered slice of recent conversations and uses CSS clipping plus
// a soft bottom fade when conversations overflow, so resizing the window or
// dragging the chat-group divider reveals rows smoothly without discrete pops
// or leftover bottom gaps.

var WBC_DEFAULT_RECENT_OVERVIEW_LIMIT = 36;
var WBC_RECENT_BUFFER_CHUNK = 12;
var WBC_RECENT_OFFSCREEN_BUFFER = 10;
var WBC_DEFAULT_RECENT_CARD_HEIGHT = 46;
var WBC_DEFAULT_RECENT_CARD_STRIDE = 48;
var WBC_DEFAULT_RECENT_CHROME_HEIGHT = 38;
var WBC_DEFAULT_SHOW_ALL_HEIGHT = 34;

function parseCssPx(value) {
  var parsed = Number.parseFloat(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

function readComputedStyle(element) {
  if (!element) return null;
  var view = element.ownerDocument && element.ownerDocument.defaultView;
  var getter = view && typeof view.getComputedStyle === "function"
    ? view.getComputedStyle
    : (typeof getComputedStyle === "function" ? getComputedStyle : null);
  return getter ? getter(element) : null;
}

function readLayoutHeight(element) {
  if (!element) return 0;
  var offsetHeight = Number(element.offsetHeight);
  if (Number.isFinite(offsetHeight) && offsetHeight > 0) return offsetHeight;
  if (typeof element.getBoundingClientRect === "function") {
    var rect = element.getBoundingClientRect();
    var rectHeight = Number(rect && rect.height);
    if (Number.isFinite(rectHeight) && rectHeight > 0) return rectHeight;
  }
  return 0;
}

function wbcFitRecentCardCount(space, cardHeight, cardStride) {
  var height = Number(cardHeight);
  var stride = Number(cardStride);
  if (!Number.isFinite(space) || !Number.isFinite(height) || height <= 0) return 0;
  if (space < height) return 0;
  var effectiveStride = Number.isFinite(stride) && stride > 0 ? stride : height;
  return 1 + Math.floor((space - height) / effectiveStride);
}

function quantizeBufferedLimit(neededRows) {
  var target = Math.max(WBC_DEFAULT_RECENT_OVERVIEW_LIMIT, neededRows + WBC_RECENT_OFFSCREEN_BUFFER);
  return Math.ceil(target / WBC_RECENT_BUFFER_CHUNK) * WBC_RECENT_BUFFER_CHUNK;
}

function wbcComputeRecentViewportPlan(params) {
  params = params || {};
  var totalRecent = Math.max(0, Math.floor(Number(params.totalRecent) || 0));
  var viewportHeight = Number(params.viewportHeight);
  if (!totalRecent) {
    return {
      renderLimit: WBC_DEFAULT_RECENT_OVERVIEW_LIMIT,
      visibleFitCount: 0,
      hasOverflow: false,
      clipped: false,
    };
  }
  if (!Number.isFinite(viewportHeight) || viewportHeight <= 0) {
    var fallbackFit = Math.min(totalRecent, 10);
    var fallbackOverflow = totalRecent > fallbackFit;
    return {
      renderLimit: WBC_DEFAULT_RECENT_OVERVIEW_LIMIT,
      visibleFitCount: fallbackFit,
      hasOverflow: fallbackOverflow,
      clipped: fallbackOverflow,
    };
  }

  var pinnedHeight = Math.max(0, Number(params.pinnedHeight) || 0);
  var recentChromeHeight = Math.max(0, Number(params.recentChromeHeight) || 0);
  var cardHeight = Number(params.cardHeight) > 0 ? Number(params.cardHeight) : WBC_DEFAULT_RECENT_CARD_HEIGHT;
  var cardStride = Number(params.cardStride) > 0 ? Number(params.cardStride) : Math.max(cardHeight, WBC_DEFAULT_RECENT_CARD_STRIDE);
  var showAllHeight = Math.max(0, Number(params.showAllHeight) || WBC_DEFAULT_SHOW_ALL_HEIGHT);

  var available = viewportHeight - pinnedHeight - recentChromeHeight;
  var fitWithoutButton = wbcFitRecentCardCount(available, cardHeight, cardStride);
  if (totalRecent <= fitWithoutButton) {
    return {
      renderLimit: Math.max(WBC_DEFAULT_RECENT_OVERVIEW_LIMIT, totalRecent),
      visibleFitCount: totalRecent,
      hasOverflow: false,
      clipped: false,
    };
  }

  var canClip = available >= cardHeight + showAllHeight;
  var visibleFitCount = Math.max(1, wbcFitRecentCardCount(available - showAllHeight, cardHeight, cardStride));
  var neededToCover = Math.max(1, Math.ceil(Math.max(0, available) / cardStride) + 2);
  var renderLimit = canClip
    ? quantizeBufferedLimit(neededToCover)
    : Math.max(1, visibleFitCount);

  return {
    renderLimit: renderLimit,
    visibleFitCount: Math.min(totalRecent - 1, visibleFitCount),
    hasOverflow: true,
    clipped: canClip,
  };
}

function measureCardStride(cards, cardHeight, itemsEl) {
  var itemsStyle = readComputedStyle(itemsEl);
  var itemsGap = parseCssPx(itemsStyle && (itemsStyle.rowGap || itemsStyle.gap));
  var fallbackStride = cardHeight + (itemsGap > 0 ? itemsGap : 2);
  if (cards.length < 2) return fallbackStride;
  var firstCard = cards[0];
  var secondCard = cards[1];
  var offsetDelta = Number(secondCard.offsetTop) - Number(firstCard.offsetTop);
  if (Number.isFinite(offsetDelta) && offsetDelta > 0) return offsetDelta;
  if (typeof firstCard.getBoundingClientRect === "function" && typeof secondCard.getBoundingClientRect === "function") {
    var rectDelta = secondCard.getBoundingClientRect().top - firstCard.getBoundingClientRect().top;
    if (rectDelta > 0) return rectDelta;
  }
  return fallbackStride;
}

function measureCardGeometry(recentSection) {
  if (!recentSection || typeof recentSection.querySelectorAll !== "function") {
    return { cardHeight: WBC_DEFAULT_RECENT_CARD_HEIGHT, cardStride: WBC_DEFAULT_RECENT_CARD_STRIDE };
  }
  var itemsEl = recentSection.querySelector(".wbc-rail-section-items");
  var cards = recentSection.querySelectorAll(".wbc-rail-section-items > .wbc-chat-card");
  if (!cards || !cards.length) {
    return { cardHeight: WBC_DEFAULT_RECENT_CARD_HEIGHT, cardStride: WBC_DEFAULT_RECENT_CARD_STRIDE };
  }
  var firstCard = cards[0];
  var firstHeight = readLayoutHeight(firstCard);
  if (firstHeight <= 0) {
    return { cardHeight: WBC_DEFAULT_RECENT_CARD_HEIGHT, cardStride: WBC_DEFAULT_RECENT_CARD_STRIDE };
  }
  var firstStyle = readComputedStyle(firstCard);
  var cardHeight = firstHeight + parseCssPx(firstStyle && firstStyle.marginTop) + parseCssPx(firstStyle && firstStyle.marginBottom);
  return {
    cardHeight: cardHeight,
    cardStride: measureCardStride(cards, cardHeight, itemsEl),
  };
}

function measureRecentChrome(recentSection, hasPinned) {
  if (!recentSection) return WBC_DEFAULT_RECENT_CHROME_HEIGHT + (hasPinned ? 4 : 0);
  var style = readComputedStyle(recentSection);
  var paddingY = parseCssPx(style && style.paddingTop) + parseCssPx(style && style.paddingBottom);
  var gap = parseCssPx(style && (style.rowGap || style.gap));
  var labelEl = typeof recentSection.querySelector === "function" ? recentSection.querySelector(".wbc-rail-section-label") : null;
  var labelHeight = readLayoutHeight(labelEl) || 30;
  return paddingY + gap + labelHeight;
}

function measureShowAllFootprint(primaryElement) {
  var dock = primaryElement && typeof primaryElement.querySelector === "function"
    ? (primaryElement.querySelector(".wbc-rail-show-all-dock") || primaryElement.querySelector(".wbc-rail-show-all"))
    : null;
  var height = readLayoutHeight(dock);
  if (height <= 0) return WBC_DEFAULT_SHOW_ALL_HEIGHT;
  var style = readComputedStyle(dock);
  return Math.max(0, height + parseCssPx(style && style.marginTop) + parseCssPx(style && style.marginBottom));
}

function wbcMeasureRecentListMetrics(primaryElement) {
  if (!primaryElement) return null;
  var rawHeight = Number(primaryElement.clientHeight);
  if ((!Number.isFinite(rawHeight) || rawHeight <= 0) && typeof primaryElement.getBoundingClientRect === "function") {
    rawHeight = Number(primaryElement.getBoundingClientRect().height);
  }
  if (!Number.isFinite(rawHeight) || rawHeight <= 0) return null;

  var primaryStyle = readComputedStyle(primaryElement);
  var viewportHeight = Math.floor(rawHeight - parseCssPx(primaryStyle && primaryStyle.paddingTop) - parseCssPx(primaryStyle && primaryStyle.paddingBottom));
  if (viewportHeight <= 0) return null;

  var pinnedSection = typeof primaryElement.querySelector === "function"
    ? primaryElement.querySelector(".wbc-rail-section-pinned")
    : null;
  var recentSection = typeof primaryElement.querySelector === "function"
    ? primaryElement.querySelector(".wbc-rail-section-recent")
    : null;
  var pinnedHeight = readLayoutHeight(pinnedSection);
  var recentChromeHeight = measureRecentChrome(recentSection, pinnedHeight > 0);
  var cardGeometry = measureCardGeometry(recentSection);
  var showAllHeight = measureShowAllFootprint(primaryElement);

  return {
    viewportHeight: viewportHeight,
    pinnedHeight: pinnedHeight,
    recentChromeHeight: recentChromeHeight,
    cardHeight: cardGeometry.cardHeight,
    cardStride: cardGeometry.cardStride,
    showAllHeight: showAllHeight,
  };
}

export {
  WBC_DEFAULT_RECENT_CARD_HEIGHT,
  WBC_DEFAULT_RECENT_CARD_STRIDE,
  WBC_DEFAULT_RECENT_CHROME_HEIGHT,
  WBC_DEFAULT_RECENT_OVERVIEW_LIMIT,
  WBC_DEFAULT_SHOW_ALL_HEIGHT,
  wbcComputeRecentViewportPlan,
  wbcFitRecentCardCount,
  wbcMeasureRecentListMetrics,
}
