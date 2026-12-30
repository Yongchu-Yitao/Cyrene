(function () {
  var pdfjsAnalysisPageTextCache = new WeakMap();

  function isLayoutResizing() {
    var classes = document.body && document.body.classList;
    return !!(classes && (
      classes.contains('wbc-resizing-side-agent')
      || classes.contains('wbc-resizing-pane-column')
      || classes.contains('wbc-resizing-pane-row')
      || classes.contains('wb-col-resizing')
    ));
  }

  function runningGridTransitions(container) {
    var running = [];
    if (!container || typeof container.closest !== 'function') return running;
    var nodes = [];
    var layout = container.closest('.wbc-pane-layout');
    var page = container.closest('.wbc-page');
    if (layout) nodes.push(layout);
    if (page && page !== layout) nodes.push(page);
    for (var i = 0; i < nodes.length; i++) {
      if (typeof nodes[i].getAnimations !== 'function') continue;
      var anims = nodes[i].getAnimations();
      for (var j = 0; j < anims.length; j++) {
        var anim = anims[j];
        if (anim && anim.transitionProperty === 'grid-template-columns' && anim.playState === 'running') {
          running.push(anim);
        }
      }
    }
    return running;
  }

  function waitForLayoutTransition(container, signal) {
    var running = runningGridTransitions(container);
    if (!running.length) return Promise.resolve();
    return new Promise(function (resolve) {
      var done = false;
      function finish() {
        if (done) return;
        done = true;
        window.clearTimeout(fallbackTimer);
        if (signal) signal.removeEventListener('abort', finish);
        resolve();
      }
      var fallbackTimer = window.setTimeout(finish, 450);
      if (signal) signal.addEventListener('abort', finish, { once: true });
      function awaitCurrent(current) {
        Promise.all(current.map(function (anim) {
          return anim.finished.catch(function () {});
        })).then(function () {
          if (done || (signal && signal.aborted)) {
            finish();
            return;
          }
          // A continuous window resize cancels and replaces the active
          // grid-template-columns transition on each frame. Keep waiting until
          // no replacement transition is running.
          var next = runningGridTransitions(container);
          if (next.length) {
            window.clearTimeout(fallbackTimer);
            fallbackTimer = window.setTimeout(finish, 450);
            awaitCurrent(next);
            return;
          }
          finish();
        });
      }
      awaitCurrent(running);
    });
  }

  // ---- PDFViewer setup ----
  // Creates the container DOM and constructs a PDFViewer.
  // Disconnect the fit-width observer when the preview unmounts.
  function pdfjsSetupViewer(container, onFit) {
    container.innerHTML = '';
    container.style.overflow = 'auto';
    container.style.position = 'absolute';
    container.style.inset = '0';
    container.style.contain = 'strict';
    var viewerEl = document.createElement('div');
    viewerEl.className = 'pdfViewer';
    // Chromium uses the UI language for generic DOM fonts even with lang="".
    // Keep untagged pages in the default font locale used by PDF.js's measuring
    // canvas. A PDF with a declared language sets it on the inner viewer.
    container.lang = 'und';
    viewerEl.style.height = '100%';
    viewerEl.style.width = '100%';
    container.appendChild(viewerEl);

    var viewerAbort = new AbortController();
    var eventBus = new window.pdfjsViewer.EventBus();
    var viewer = new window.pdfjsViewer.PDFViewer({
      container: container,
      viewer: viewerEl,
      eventBus: eventBus,
      imageResourcesPath: '/static/app/pdfjs/images/',
      textLayerMode: 1,
      annotationMode: window.pdfjsLib.AnnotationMode.ENABLE,
      abortSignal: viewerAbort.signal,
    });
    var width = 0;
    var resizeTimer = 0;
    var awaitingTransition = false;
    var windowResizeActive = false;
    var windowResizeTimer = 0;
    var embeddedInWorkbench = !!(container.closest && container.closest('.wbc-viewer'));
    var pointerInside = false;
    function hasSelectionInside() {
      var sel = document.getSelection && document.getSelection();
      if (!sel || sel.isCollapsed) return false;
      return container.contains(sel.anchorNode) || container.contains(sel.focusNode);
    }
    function setTextLayerIdle(idle) {
      if (idle) viewerEl.setAttribute('data-pdf-text-idle', '1');
      else viewerEl.removeAttribute('data-pdf-text-idle');
    }
    function setPdfResizing(active) {
      if (active) viewerEl.setAttribute('data-pdf-resizing', '1');
      else viewerEl.removeAttribute('data-pdf-resizing');
    }
    function syncOffscreenTextLayers() {
      if (viewerAbort.signal.aborted || !viewer._pages || !viewer._pages.length) return;
      var visible = null;
      try { visible = viewer._getVisiblePages(); } catch (error) { return; }
      var firstId = visible && visible.first ? visible.first.id : 1;
      var lastId = visible && visible.last ? visible.last.id : firstId;
      var minKeep = firstId - 1;
      var maxKeep = lastId + 1;
      var pages = viewer._pages;
      for (var p = 0; p < pages.length; p++) {
        var pageView = pages[p];
        var pageDiv = pageView && pageView.div;
        if (!pageDiv) continue;
        var offscreen = pageView.id < minKeep || pageView.id > maxKeep;
        if (offscreen) {
          if (!pageDiv.hasAttribute('data-pdf-page-offscreen')) {
            pageDiv.setAttribute('data-pdf-page-offscreen', '1');
          }
        } else if (pageDiv.hasAttribute('data-pdf-page-offscreen')) {
          pageDiv.removeAttribute('data-pdf-page-offscreen');
        }
      }
    }
    if (embeddedInWorkbench && !(container.matches && container.matches(':hover')) && !hasSelectionInside()) {
      setTextLayerIdle(true);
    }
    function wakeTextLayer() {
      pointerInside = true;
      setTextLayerIdle(false);
    }
    function onPointerLeave() {
      pointerInside = false;
      if (embeddedInWorkbench && !hasSelectionInside()) setTextLayerIdle(true);
    }
    function onSelectionChange() {
      if (!embeddedInWorkbench) return;
      if (hasSelectionInside()) setTextLayerIdle(false);
      else if (!pointerInside) setTextLayerIdle(true);
    }
    function onWindowKeyDown(event) {
      if (!embeddedInWorkbench || !event) return;
      if ((event.metaKey || event.ctrlKey) && /^(f|a)$/i.test(String(event.key || ''))) {
        setTextLayerIdle(false);
      }
    }
    function clearResizeTimer() {
      if (resizeTimer) {
        window.clearTimeout(resizeTimer);
        resizeTimer = 0;
      }
    }
    function clearWindowResizeTimer() {
      if (windowResizeTimer) {
        window.clearTimeout(windowResizeTimer);
        windowResizeTimer = 0;
      }
    }
    function fitWidth() {
      clearResizeTimer();
      if (viewerAbort.signal.aborted || !container.clientWidth || !viewer.pagesCount || isLayoutResizing()) return;
      width = container.clientWidth;
      viewer.currentScaleValue = 'page-width';
      syncOffscreenTextLayers();
      if (onFit) onFit(viewer.currentScale);
    }
    function needsWidthFit() {
      return container.clientWidth > 0
        && container.clientWidth !== width
        && (!width || viewer.currentScaleValue === 'page-width');
    }
    function scheduleDebouncedFit(delayMs) {
      clearResizeTimer();
      resizeTimer = window.setTimeout(function () {
        resizeTimer = 0;
        if (
          !viewerAbort.signal.aborted
          && !isLayoutResizing()
          && !windowResizeActive
          && !runningGridTransitions(container).length
          && needsWidthFit()
        ) {
          fitWidth();
        }
      }, delayMs);
    }
    function onWindowResize() {
      if (viewerAbort.signal.aborted || !viewer.pagesCount) return;
      windowResizeActive = true;
      setPdfResizing(true);
      clearResizeTimer();
      clearWindowResizeTimer();
      windowResizeTimer = window.setTimeout(function () {
        windowResizeTimer = 0;
        windowResizeActive = false;
        if (viewerAbort.signal.aborted || isLayoutResizing()) return;
        if (runningGridTransitions(container).length) {
          onResize();
          return;
        }
        setPdfResizing(false);
        if (needsWidthFit()) fitWidth();
        else syncOffscreenTextLayers();
      }, 220);
    }
    function onResize() {
      if (viewerAbort.signal.aborted || !viewer.pagesCount || isLayoutResizing() || windowResizeActive) return;
      if (!needsWidthFit()) return;
      if (runningGridTransitions(container).length) {
        setPdfResizing(true);
        if (!awaitingTransition) {
          awaitingTransition = true;
          waitForLayoutTransition(container, viewerAbort.signal).then(function () {
            awaitingTransition = false;
            if (!windowResizeActive) setPdfResizing(false);
            if (!viewerAbort.signal.aborted && !isLayoutResizing() && !windowResizeActive && needsWidthFit()) {
              fitWidth();
            }
          });
        }
        return;
      }
      if (!width) {
        fitWidth();
        return;
      }
      scheduleDebouncedFit(200);
    }
    function onSplitResizeEnd() {
      if (viewerAbort.signal.aborted || !viewer.pagesCount || isLayoutResizing()) return;
      setPdfResizing(false);
      if (needsWidthFit()) fitWidth();
      else syncOffscreenTextLayers();
    }
    function onRightResize(event) {
      if (event && event.detail && event.detail.phase === 'end') onSplitResizeEnd();
    }
    eventBus.on('pagesinit', fitWidth);
    eventBus.on('updateviewarea', syncOffscreenTextLayers);
    eventBus.on('textlayerrendered', syncOffscreenTextLayers);
    container.addEventListener('pointerenter', wakeTextLayer, { passive: true });
    container.addEventListener('pointerdown', wakeTextLayer, { passive: true });
    container.addEventListener('touchstart', wakeTextLayer, { passive: true });
    container.addEventListener('focusin', wakeTextLayer, { passive: true });
    container.addEventListener('pointerleave', onPointerLeave, { passive: true });
    document.addEventListener('selectionchange', onSelectionChange);
    window.addEventListener('keydown', onWindowKeyDown);
    var observer = new ResizeObserver(onResize);
    observer.observe(container);
    window.addEventListener('resize', onWindowResize);
    window.addEventListener('workbench:split-resize-end', onSplitResizeEnd);
    window.addEventListener('workbench:right-resize', onRightResize);
    function disconnect() {
      clearResizeTimer();
      clearWindowResizeTimer();
      viewerAbort.abort();
      observer.disconnect();
      eventBus.off('pagesinit', fitWidth);
      eventBus.off('updateviewarea', syncOffscreenTextLayers);
      eventBus.off('textlayerrendered', syncOffscreenTextLayers);
      container.removeEventListener('pointerenter', wakeTextLayer);
      container.removeEventListener('pointerdown', wakeTextLayer);
      container.removeEventListener('touchstart', wakeTextLayer);
      container.removeEventListener('focusin', wakeTextLayer);
      container.removeEventListener('pointerleave', onPointerLeave);
      document.removeEventListener('selectionchange', onSelectionChange);
      window.removeEventListener('keydown', onWindowKeyDown);
      window.removeEventListener('resize', onWindowResize);
      window.removeEventListener('workbench:split-resize-end', onSplitResizeEnd);
      window.removeEventListener('workbench:right-resize', onRightResize);
    }
    return { viewer: viewer, eventBus: eventBus, disconnect: disconnect };
  }

  // ---- Stream + load PDF document ----
  // Let PDF.js own the network request so it can use range requests and begin
  // parsing before the entire file has been buffered in renderer memory.
  // `signal` — optional AbortSignal used to destroy the PDF.js loading task.
  // Returns a promise that resolves with the pdf document (numPages, etc.)
  function pdfjsLoadPdf(url, viewer, signal) {
    var loadingTask = window.pdfjsLib.getDocument({
      url: url,
      withCredentials: true,
    });
    var abortLoading = function () {
      try { loadingTask.destroy(); } catch (error) {}
    };

    if (signal && signal.aborted) {
      abortLoading();
      return Promise.reject(signal.reason || new DOMException('PDF loading aborted', 'AbortError'));
    }
    if (signal) signal.addEventListener('abort', abortLoading, { once: true });

    return loadingTask.promise
      .then(function (doc) {
        return waitForLayoutTransition(viewer && viewer.container, signal).then(function () {
          if (signal && signal.aborted) {
            try { doc.destroy(); } catch (error) {}
            throw (signal.reason || new DOMException('PDF loading aborted', 'AbortError'));
          }
          viewer.setDocument(doc);
          return doc;
        });
      })
      .finally(function () {
        if (signal) signal.removeEventListener('abort', abortLoading);
      });
  }

  function pdfjsGetSelectedText(container) {
    var selection = document.getSelection();
    if (!selection || !container.contains(selection.anchorNode) || !container.contains(selection.focusNode)) return '';
    // Match TextLayerBuilder's native clipboard normalization.
    return window.pdfjsLib.normalizeUnicode(selection.toString()).replace(/\x00/g, '');
  }

  function pdfjsSelectionPageNumbers(container, totalPages, fallbackPage) {
    var currentPage = Math.max(1, Math.min(totalPages || 1, Number(fallbackPage) || 1));

    function pageNumberForNode(node) {
      if (node && node.nodeType === 3) node = node.parentNode;
      while (node && node !== container) {
        if (node.nodeType === 1 && node.classList && node.classList.contains('page')) {
          var value = Number(node.dataset && node.dataset.pageNumber || node.getAttribute && node.getAttribute('data-page-number'));
          return value >= 1 && value <= totalPages ? value : 0;
        }
        node = node.parentNode;
      }
      return 0;
    }

    var selection = document.getSelection();
    var selectedPages = [];
    if (selection && selection.rangeCount && !selection.isCollapsed) {
      var anchorPage = pageNumberForNode(selection.anchorNode);
      var focusPage = pageNumberForNode(selection.focusNode);
      if (anchorPage) selectedPages.push(anchorPage);
      if (focusPage && focusPage !== anchorPage) selectedPages.push(focusPage);
    }
    if (!selectedPages.length) selectedPages.push(currentPage);
    return selectedPages.sort(function (a, b) { return a - b; });
  }

  function pdfjsTextFromContent(content) {
    var output = '';
    var items = content && Array.isArray(content.items) ? content.items : [];
    for (var index = 0; index < items.length; index++) {
      var item = items[index] || {};
      var value = typeof item.str === 'string' ? item.str : '';
      if (!value) continue;
      if (output && !/[\s\n]$/.test(output) && !/^[,.;:!?，。；：！？、)\]}]/.test(value)) output += ' ';
      output += value;
      output += item.hasEOL ? '\n' : ' ';
    }
    return output
      .replace(/[ \t]+\n/g, '\n')
      .replace(/[ \t]{2,}/g, ' ')
      .replace(/\n{3,}/g, '\n\n')
      .trim();
  }

  function pdfjsAnalysisPageText(pdfDocument, pageNumber) {
    var documentCache = pdfjsAnalysisPageTextCache.get(pdfDocument);
    if (!documentCache) {
      documentCache = new Map();
      pdfjsAnalysisPageTextCache.set(pdfDocument, documentCache);
    }
    if (!documentCache.has(pageNumber)) {
      documentCache.set(pageNumber, pdfDocument.getPage(pageNumber)
        .then(function (page) { return page.getTextContent(); })
        .then(pdfjsTextFromContent)
        .catch(function () { return ''; }));
    }
    return documentCache.get(pageNumber);
  }

  function pdfjsRunWithConcurrency(values, concurrency, worker) {
    var results = new Array(values.length);
    var nextIndex = 0;
    function runNext() {
      var index = nextIndex++;
      if (index >= values.length) return Promise.resolve();
      return Promise.resolve(worker(values[index], index)).then(function (result) {
        results[index] = result;
        return runNext();
      });
    }
    var runners = [];
    for (var index = 0; index < Math.min(concurrency, values.length); index++) runners.push(runNext());
    return Promise.all(runners).then(function () { return results; });
  }

  // Build a lightweight document index. The LLM receives these page previews
  // and decides which pages are relevant; fixed neighbouring-page heuristics
  // are deliberately avoided.
  function pdfjsBuildAnalysisInventory(container, viewer, fallbackPage) {
    var pdfDocument = viewer && viewer.pdfDocument;
    var totalPages = pdfDocument ? Number(pdfDocument.numPages) || 0 : 0;
    var currentPage = Math.max(1, Math.min(totalPages || 1, Number(fallbackPage) || 1));
    var emptyInventory = {
      current_page: currentPage,
      total_pages: totalPages,
      selected_pages: [],
      page_previews: [],
    };
    if (!container || !pdfDocument || !totalPages) return Promise.resolve(emptyInventory);

    var selectedPages = pdfjsSelectionPageNumbers(container, totalPages, currentPage);
    var pageNumbers = [];
    for (var pageNumber = 1; pageNumber <= totalPages; pageNumber++) pageNumbers.push(pageNumber);
    return pdfjsRunWithConcurrency(pageNumbers, 4, function (number) {
      return pdfjsAnalysisPageText(pdfDocument, number).then(function (text) {
        return { page_number: number, text: text.slice(0, 700) };
      });
    }).then(function (pagePreviews) {
      return {
        current_page: currentPage,
        total_pages: totalPages,
        selected_pages: selectedPages,
        page_previews: pagePreviews.filter(function (page) { return !!page.text; }),
      };
    });
  }

  // After the planning agent chooses a reference range, retrieve only those
  // pages at full fidelity for the final analysis call.
  function pdfjsExtractAnalysisContext(viewer, pageNumbers, inventory, planReason) {
    var pdfDocument = viewer && viewer.pdfDocument;
    var totalPages = pdfDocument ? Number(pdfDocument.numPages) || 0 : 0;
    var selectedPages = inventory && Array.isArray(inventory.selected_pages) ? inventory.selected_pages : [];
    var normalized = [];
    (Array.isArray(pageNumbers) ? pageNumbers : []).forEach(function (value) {
      var number = Number(value);
      if (number >= 1 && number <= totalPages && normalized.indexOf(number) < 0) normalized.push(number);
    });
    selectedPages.forEach(function (number) {
      if (number >= 1 && number <= totalPages && normalized.indexOf(number) < 0) normalized.unshift(number);
    });
    normalized = normalized.slice(0, 5).sort(function (a, b) { return a - b; });
    if (!pdfDocument) normalized = [];

    return Promise.all(normalized.map(function (pageNumber) {
      return pdfjsAnalysisPageText(pdfDocument, pageNumber).then(function (text) {
        return { page_number: pageNumber, text: text.slice(0, 7000) };
      });
    })).then(function (pages) {
      var remaining = 20000;
      var boundedPages = [];
      pages.forEach(function (page) {
        if (!page.text || remaining <= 0) return;
        var text = page.text.slice(0, remaining);
        boundedPages.push({ page_number: page.page_number, text: text });
        remaining -= text.length;
      });
      return {
        current_page: inventory && inventory.current_page || 1,
        total_pages: totalPages,
        selected_pages: selectedPages,
        pages: boundedPages,
        plan_reason: String(planReason || '').slice(0, 600),
      };
    });
  }

  // Some review/manuscript PDFs inject tiny line numbers after every text
  // line. Those text objects sit in the column gutter and become part of the
  // browser range, even though the pointer never entered the next column.
  // Exclude only those tiny numeric objects (and their leading spacer) from the
  // transparent text layer; the canvas-rendered PDF remains unchanged.
  function pdfjsInstallSelectionSanitizer(container, viewer, eventBus) {
    var ctrl = new AbortController();
    var pendingTimers = new Set();

    function median(values) {
      if (!values.length) return 0;
      values.sort(function (a, b) { return a - b; });
      var middle = Math.floor(values.length / 2);
      return values.length % 2 ? values[middle] : (values[middle - 1] + values[middle]) / 2;
    }

    function inlineFontHeight(div) {
      return parseFloat(div.style && div.style.getPropertyValue('--font-height')) || 0;
    }

    function sanitizePage(pageNumber) {
      if (ctrl.signal.aborted) return;
      var pageView = (viewer._pages || [])[pageNumber - 1];
      var page = pageView && pageView.div;
      var highlighter = pageView && (pageView._textHighlighter || (pageView.textLayer && pageView.textLayer.highlighter));
      if (!page || !highlighter) return;
      var divs = highlighter.textDivs || [];
      var strings = highlighter.textContentItemsStr || [];
      if (!divs.length) return;

      // Phase 1 (READ ONLY): avoid interleaving DOM style writes with style or
      // layout reads across thousands of word/space spans.
      var spaceDivs = [];
      var normalSizes = [];
      var fallbackSizeDivs = [];
      var numericIndices = [];
      var useInlineSizes = true;
      for (var i = 0; i < divs.length; i++) {
        var value = strings[i] || '';
        var div = divs[i];
        if (value === ' ') spaceDivs.push(div);
        var trimmed = value.trim();
        if (trimmed.length >= 3) {
          var size = inlineFontHeight(div);
          if (size > 0) {
            normalSizes.push(size);
          } else {
            useInlineSizes = false;
            fallbackSizeDivs.push(div);
          }
        }
        if (/^\d{1,3}$/.test(trimmed)) numericIndices.push(i);
      }
      if (!useInlineSizes && fallbackSizeDivs.length) {
        normalSizes = [];
        for (var f = 0; f < divs.length; f++) {
          if ((strings[f] || '').trim().length >= 3) {
            var computed = parseFloat(getComputedStyle(divs[f]).fontSize) || 0;
            if (computed > 0) normalSizes.push(computed);
          }
        }
      }
      var normalSize = median(normalSizes);

      var skipDivs = [];
      var skipSpaceDivs = [];
      if (normalSize > 0 && numericIndices.length) {
        var unrotated = ((pageView.rotation || 0) % 360) === 0;
        var pageRect = null;
        for (var n = 0; n < numericIndices.length; n++) {
          var idx = numericIndices[n];
          var numDiv = divs[idx];
          var numSize = useInlineSizes
            ? (inlineFontHeight(numDiv) || normalSize)
            : (parseFloat(getComputedStyle(numDiv).fontSize) || normalSize);
          if (numSize >= normalSize * 0.72) continue;

          var relativeX = NaN;
          var inlineLeft = unrotated && numDiv.style ? numDiv.style.left : '';
          if (inlineLeft && inlineLeft.charAt(inlineLeft.length - 1) === '%') {
            relativeX = parseFloat(inlineLeft) / 100;
          } else {
            if (!pageRect) pageRect = page.getBoundingClientRect();
            if (pageRect.width > 0) {
              relativeX = (numDiv.getBoundingClientRect().left - pageRect.left) / pageRect.width;
            }
          }
          var inColumnNumberBand = relativeX >= 0.48 && relativeX <= 0.56;
          var inRightMarginNumberBand = relativeX >= 0.9;
          if (!inColumnNumberBand && !inRightMarginNumberBand) continue;

          skipDivs.push(numDiv);
          var previous = divs[idx - 1];
          if (previous && /^\s*$/.test(strings[idx - 1] || '')) {
            skipSpaceDivs.push(previous);
          }
        }
      }

      // Phase 2 (WRITE ONLY): apply all style/dataset mutations without
      // triggering synchronous style recalculation.
      // Chromium can hit the neighbouring space at a fractional pixel on a
      // glyph edge. Keep spaces selectable, but give the word priority.
      for (var s = 0; s < spaceDivs.length; s++) {
        spaceDivs[s].style.zIndex = '0';
      }
      for (var k = 0; k < skipDivs.length; k++) {
        skipDivs[k].dataset.pdfSelectionSkip = 'line-number';
        skipDivs[k].style.visibility = 'hidden';
      }
      for (var m = 0; m < skipSpaceDivs.length; m++) {
        skipSpaceDivs[m].dataset.pdfSelectionSkip = 'line-number-space';
        skipSpaceDivs[m].style.visibility = 'hidden';
      }
    }

    function onTextLayerRendered(event) {
      if (ctrl.signal.aborted) return;
      var pageNumber = event.pageNumber;
      var timerId = window.setTimeout(function () {
        pendingTimers.delete(timerId);
        sanitizePage(pageNumber);
      }, 0);
      pendingTimers.add(timerId);
    }

    eventBus.on('textlayerrendered', onTextLayerRendered);
    ctrl.signal.addEventListener('abort', function () {
      eventBus.off('textlayerrendered', onTextLayerRendered);
      pendingTimers.forEach(function (timerId) { window.clearTimeout(timerId); });
      pendingTimers.clear();
    }, { once: true });
    return ctrl;
  }

  function ensurePdfJsReady() {
    if (
      typeof window !== "undefined"
      && window.CyreneUI
      && window.CyreneUI.lazyAssets
      && typeof window.CyreneUI.lazyAssets.ensurePdfJs === "function"
    ) {
      return window.CyreneUI.lazyAssets.ensurePdfJs();
    }
    if (typeof window !== "undefined" && window.pdfjsLib && window.pdfjsViewer) {
      return Promise.resolve({ lib: window.pdfjsLib, viewer: window.pdfjsViewer });
    }
    return Promise.reject(new Error("PDF.js loader unavailable"));
  }

  function pdfjsSurroundingText(container, pageNum, selectedText) {
    var pageEl = container.querySelector('.page[data-page-number="' + pageNum + '"]');
    var textLayer = pageEl && pageEl.querySelector('.textLayer');
    if (!textLayer) return { beforeContext: '', afterContext: '' };
    var pageText = String(textLayer.textContent || '').replace(/\s+/g, ' ');
    var needle = selectedText.replace(/\s+/g, ' ').slice(0, 80);
    var idx = needle ? pageText.indexOf(needle) : -1;
    if (idx < 0) return { beforeContext: '', afterContext: '' };
    return {
      beforeContext: pageText.slice(Math.max(0, idx - 260), idx).trim(),
      afterContext: pageText.slice(idx + needle.length, idx + needle.length + 260).trim(),
    };
  }

  function pdfjsGetSelectionContext(container, fallbackPage) {
    var selection = document.getSelection();
    if (!selection || selection.isCollapsed || !selection.rangeCount) return null;
    if (!container || !container.contains(selection.anchorNode) || !container.contains(selection.focusNode)) return null;
    var selectedText = pdfjsGetSelectedText(container).trim();
    if (!selectedText) return null;
    var pageEls = container.querySelectorAll('.page[data-page-number]');
    var pages = pdfjsSelectionPageNumbers(container, pageEls.length || 1, fallbackPage);
    var firstPage = pages[0] || fallbackPage || 1;
    var around = pdfjsSurroundingText(container, firstPage, selectedText);
    return {
      selectedText: selectedText,
      page: firstPage,
      pages: pages,
      beforeContext: around.beforeContext,
      afterContext: around.afterContext,
      range: selection.getRangeAt(0),
    };
  }

  var pdfService = {
    ensureReady: ensurePdfJsReady,
    setupViewer: pdfjsSetupViewer,
    loadPdf: pdfjsLoadPdf,
    getSelectedText: pdfjsGetSelectedText,
    selectionPageNumbers: pdfjsSelectionPageNumbers,
    getSelectionContext: pdfjsGetSelectionContext,
    buildAnalysisInventory: pdfjsBuildAnalysisInventory,
    extractAnalysisContext: pdfjsExtractAnalysisContext,
    installSelectionSanitizer: pdfjsInstallSelectionSanitizer,
  };
  Object.defineProperties(pdfService, {
    lib: {
      enumerable: true,
      configurable: true,
      get: function () { return typeof window !== "undefined" ? window.pdfjsLib : undefined; },
    },
    viewer: {
      enumerable: true,
      configurable: true,
      get: function () { return typeof window !== "undefined" ? window.pdfjsViewer : undefined; },
    },
  });
  window.CyreneUI.pdf = window.CyreneUI.register("pdf", pdfService);
})();
