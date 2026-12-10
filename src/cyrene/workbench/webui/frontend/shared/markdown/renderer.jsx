// One Markdown/sanitization pipeline shared by Workbench features. Callers may
// select their historical fallback and DOMPurify options without duplicating
// parse/sanitize ordering.
(function (root, createRenderCache) {
  "use strict";

  var renderCache = createRenderCache(root);

  function rendererT(key, fallback, params) {
    var resolved = fallback;
    try {
      var i18n = root.CyreneUI && root.CyreneUI.require("i18n");
      resolved = i18n && typeof i18n.t === "function" ? i18n.t(key, params || null, fallback) : fallback;
    } catch (error) {
      resolved = fallback;
    }
    // The standalone renderer is also used before the i18n service is
    // registered (and by the Node-side contract tests). Keep its fallback
    // human-readable by expanding the same simple `{name}` placeholders as
    // the Workbench translator does.
    Object.keys(params || {}).forEach(function (name) {
      resolved = String(resolved).split("{" + name + "}").join(String(params[name]));
    });
    return resolved;
  }

  function installCjkAutolinkBoundary() {
    if (
      !root.marked
      || typeof root.marked.use !== "function"
      || !root.marked.Tokenizer
      || root.marked.__cyreneCjkAutolinkBoundary
    ) return;

    var defaultUrlTokenizer = root.marked.Tokenizer.prototype.url;
    if (typeof defaultUrlTokenizer !== "function") return;
    // Marked's GFM bare-URL rule stops only at whitespace / `<`. Without this
    // override, `www.example.com），后文` becomes one link because CJK prose
    // commonly has no spaces. Keep explicit Markdown links untouched and trim
    // only auto-detected URLs at full-width / CJK punctuation boundaries.
    var cjkBoundary = /[，。；：！？、（）［］｛｝《》〈〉「」『』【】〔〕〖〗〘〙〚〛]/u;
    root.marked.use({
      tokenizer: {
        url: function (source) {
          var token = defaultUrlTokenizer.call(this, source);
          if (!token || typeof token.raw !== "string") return token || false;
          var boundaryIndex = token.raw.search(cjkBoundary);
          if (boundaryIndex <= 0) return token;
          return defaultUrlTokenizer.call(this, token.raw.slice(0, boundaryIndex) + " ");
        },
      },
    });
    root.marked.__cyreneCjkAutolinkBoundary = true;
  }

  function installStrictStrikethrough() {
    if (
      !root.marked
      || typeof root.marked.use !== "function"
      || root.marked.__cyreneStrictStrikethrough
    ) return;

    // GFM strikethrough uses paired `~~` delimiters. Marked also accepts a
    // single `~`, which makes two unrelated ranges such as `26~30℃` and
    // `25~32℃` form one cross-line <del>. Consume lone tildes as literal
    // text before Marked's built-in delimiter tokenizer sees them, while
    // leaving `~~...~~` untouched.
    root.marked.use({
      extensions: [{
        name: "cyreneSingleTilde",
        level: "inline",
        start: function (source) {
          var index = source.indexOf("~");
          return index < 0 ? undefined : index;
        },
        tokenizer: function (source) {
          if (!/^~(?!~)/.test(source)) return undefined;
          return { type: "text", raw: "~", text: "~" };
        },
      }],
    });
    root.marked.__cyreneStrictStrikethrough = true;
  }

  function installInteractiveBlocks() {
    if (
      !root.marked
      || typeof root.marked.use !== "function"
      || root.marked.__cyreneInteractiveBlocks
    ) return;

    var openingLine = /^ {0,3}:::(details|card|chart|button|actions|grid)(?:[ \t]+([^\n]*?))?[ \t]*(?:\n|$)/;
    var openingLineOnly = /^ {0,3}:::(?:details|card|chart|button|actions|grid)(?:[ \t]+[^\n]*)?[ \t]*$/;

    // Nesting is bounded: containers (:actions / :grid) may hold one level of
    // child blocks, and child blocks never nest further. The closing scan is
    // depth-aware anyway (openings increment, `:::` decrements) so a stray
    // nested directive never swallows the container's real end.
    function findClosingLine(source) {
      var offset = 0;
      var fence = null;
      var depth = 1;
      while (offset < source.length) {
        var newline = source.indexOf("\n", offset);
        var end = newline < 0 ? source.length : newline;
        var line = source.slice(offset, end);
        var rawLength = end - offset + (newline < 0 ? 0 : 1);
        if (fence) {
          var fenceClose = /^ {0,3}(`+|~+)[ \t]*$/.exec(line);
          if (
            fenceClose
            && fenceClose[1].charAt(0) === fence.character
            && fenceClose[1].length >= fence.length
          ) fence = null;
        } else {
          var fenceOpen = /^ {0,3}(`{3,}|~{3,})(?:[^\n]*)$/.exec(line);
          if (fenceOpen) {
            fence = { character: fenceOpen[1].charAt(0), length: fenceOpen[1].length };
          } else if (/^ {0,3}:::[ \t]*$/.test(line)) {
            depth -= 1;
            if (depth <= 0) return { index: offset, length: rawLength };
          } else if (openingLineOnly.test(line)) {
            depth += 1;
          }
        }
        if (newline < 0) break;
        offset += rawLength;
      }
      return null;
    }

    // The allowed child types per container; anything else (or a container
    // inside a container) fails validation and the whole block degrades to
    // plain text.
    function collectChildTypes(body) {
      var types = [];
      var fence = null;
      var lines = String(body || "").split("\n");
      for (var i = 0; i < lines.length; i++) {
        var line = lines[i];
        if (fence) {
          var fenceClose = /^ {0,3}(`+|~+)[ \t]*$/.exec(line);
          if (
            fenceClose
            && fenceClose[1].charAt(0) === fence.character
            && fenceClose[1].length >= fence.length
          ) fence = null;
          continue;
        }
        var fenceOpen = /^ {0,3}(`{3,}|~{3,})(?:[^\n]*)$/.exec(line);
        if (fenceOpen) {
          fence = { character: fenceOpen[1].charAt(0), length: fenceOpen[1].length };
          continue;
        }
        var opening = openingLine.exec(line);
        if (opening) types.push(opening[1]);
      }
      return types;
    }

    function parseGridCols(title) {
      var match = /^cols:[ \t]*([1-9][0-9]*)/.exec(String(title || "").trim());
      var cols = match ? Number(match[1]) : 1;
      return Math.max(1, Math.min(4, cols));
    }

    root.marked.use({
      extensions: [{
        name: "wbcblock",
        level: "block",
        start: function (source) {
          var match = source.match(/^ {0,3}:::(?:details|card|chart|button|actions|grid)(?:[ \t]+[^\n]*)?[ \t]*$/m);
          return match ? match.index : undefined;
        },
        tokenizer: function (source) {
          var opening = openingLine.exec(source);
          if (!opening) return undefined;
          var rest = source.slice(opening[0].length);
          var closing = findClosingLine(rest);
          if (!closing) return undefined;
          var body = rest.slice(0, closing.index);
          var rawLength = opening[0].length + closing.index + closing.length;
          var title = String(opening[2] || "").trim();
          var token = {
            type: "wbcblock",
            raw: source.slice(0, rawLength),
            blockType: opening[1],
            title: title,
            titleTokens: this.lexer.inlineTokens(title),
            specBody: body,
          };
          if (token.blockType === "chart" || token.blockType === "button") {
            // Chart and button bodies are declarative specs, never parsed as
            // Markdown.
            token.chartType = title;
            token.tokens = [];
          } else if (token.blockType === "actions" || token.blockType === "grid") {
            token.childTypes = collectChildTypes(body);
            token.cols = parseGridCols(title);
            token.tokens = this.lexer.blockTokens(body, []);
          } else {
            token.tokens = this.lexer.blockTokens(body, []);
          }
          return token;
        },
        renderer: function (token) {
          var titleHtml = token.titleTokens.length
            ? this.parser.parseInline(token.titleTokens)
            : "Details";
          var bodyHtml = this.parser.parse(token.tokens);
          var sourceAttr = ' data-wbc-source="' + escapeHtml(encodeURIComponent(String(token.raw || ""))) + '"';
          if (token.blockType === "details") {
            return '<details class="wbc-fold"' + sourceAttr + '><summary>' + titleHtml
              + '</summary><div class="wbc-fold-body">' + bodyHtml
              + '</div></details>\n';
          }
          if (token.blockType === "chart") {
            // The raw spec stays in the DOM as a fallback; the mount script
            // replaces it with the live chart when it can, and environments
            // without a chart mount simply keep the spec text visible.
            var chartSpec = root.CyreneUI.chartSpec;
            var specBody = String(token.specBody || "");
            var specHtml = '<pre class="wbc-chart-spec">' + escapeHtml(specBody) + "</pre>";
            if (chartSpec && typeof chartSpec.buildPayload === "function") {
              try {
                var payload = chartSpec.buildPayload(specBody, token.chartType);
                return '<div class="wbc-chart"' + sourceAttr + ' data-wbc-chart="' + escapeHtml(payload.json)
                  + '">' + specHtml + "</div>\n";
              } catch (error) {
                return '<div class="wbc-chart wbc-chart-error"' + sourceAttr + ' data-wbc-chart-error="'
                  + escapeHtml((error && error.message) || "invalid chart spec")
                  + '">' + specHtml + "</div>\n";
              }
            }
            return '<div class="wbc-chart wbc-chart-error"' + sourceAttr + ' data-wbc-chart-error="chart rendering is unavailable">'
              + specHtml + "</div>\n";
          }
          if (token.blockType === "button") {
            // The fallback renders a readable localized label instead of
            // the raw spec; the mount script swaps in the real <button>.
            var buttonSpec = root.CyreneUI.chartSpec;
            var buttonBody = String(token.specBody || "");
            if (buttonSpec && typeof buttonSpec.buildButtonPayload === "function") {
              try {
                var buttonPayload = buttonSpec.buildButtonPayload(buttonBody);
                return '<div class="wbc-button"' + sourceAttr + ' data-wbc-button="' + escapeHtml(buttonPayload.json)
                  + '"><pre class="wbc-button-spec">['
                  + escapeHtml(rendererT(
                    "workbenchChat.buttonSpecFallback",
                    "Button: {label}",
                    { label: buttonPayload.spec.label }
                  )) + "]</pre></div>\n";
              } catch (error) {
                return '<div class="wbc-button wbc-button-error"' + sourceAttr + ' data-wbc-button-error="'
                  + escapeHtml((error && error.message) || "invalid button spec")
                  + '"><pre class="wbc-button-spec">' + escapeHtml(buttonBody) + "</pre></div>\n";
              }
            }
            return '<div class="wbc-button wbc-button-error"' + sourceAttr + ' data-wbc-button-error="button rendering is unavailable">'
              + '<pre class="wbc-button-spec">' + escapeHtml(buttonBody) + "</pre></div>\n";
          }
          if (token.blockType === "actions") {
            // Nested blocks are validated by type: an actions row may only
            // contain buttons, and never another container.
            var actionsValid = Array.isArray(token.childTypes)
              && token.childTypes.length > 0
              && token.childTypes.every(function (type) { return type === "button"; });
            if (!actionsValid) {
              return '<div class="wbc-actions wbc-actions-error"' + sourceAttr + '><pre class="wbc-actions-spec">'
                + escapeHtml(token.specBody) + "</pre></div>\n";
            }
            return '<div class="wbc-actions"' + sourceAttr + '>' + bodyHtml + "</div>\n";
          }
          if (token.blockType === "grid") {
            var gridValid = Array.isArray(token.childTypes)
              && token.childTypes.length > 0
              && token.childTypes.every(function (type) {
                return type === "card" || type === "chart";
              });
            if (!gridValid) {
              return '<div class="wbc-grid wbc-grid-error"' + sourceAttr + '><pre class="wbc-grid-spec">'
                + escapeHtml(token.specBody) + "</pre></div>\n";
            }
            return '<div class="wbc-grid"' + sourceAttr + ' style="grid-template-columns: repeat('
              + token.cols + ', minmax(0, 1fr))">' + bodyHtml + "</div>\n";
          }
          var cardTitle = token.title
            ? '<div class="wbc-card-title">' + titleHtml + '</div>'
            : "";
          return '<div class="wbc-card"' + sourceAttr + '>' + cardTitle
            + '<div class="wbc-card-body">' + bodyHtml + '</div></div>\n';
        },
      }],
    });
    root.marked.__cyreneInteractiveBlocks = true;
  }

  installCjkAutolinkBoundary();
  installStrictStrikethrough();
  installInteractiveBlocks();

  function escapeHtml(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#039;");
  }

  function fallbackHtml(source, mode) {
    if (mode === "escaped-breaks") return escapeHtml(source).replace(/\n/g, "<br>");
    if (mode === "raw-breaks") return source.replace(/\n/g, "<br>");
    return source;
  }

  // Streaming replies hide complete and still-open interactive blocks until
  // reply_done replaces the live message. Code fences are tracked in both the
  // visible text and hidden blocks so a standalone `:::` inside code is never
  // mistaken for a directive boundary.
  function analyzeInteractiveBlocks(value) {
    var source = renderCache.normalize(value);
    if (source.indexOf(":::") < 0) {
      return { normalizedSource: source, visible: source, openInteractiveStart: -1 };
    }
    var lines = source.split("\n");
    var visible = [];
    var interactive = false;
    var interactiveStart = -1;
    var depth = 0;
    var fence = null;
    var sourceOffset = 0;
    for (var i = 0; i < lines.length; i++) {
      var line = lines[i];
      if (fence) {
        if (!interactive) visible.push(line);
        var fenceClose = /^ {0,3}(`+|~+)[ \t]*$/.exec(line);
        if (
          fenceClose
          && fenceClose[1].charAt(0) === fence.character
          && fenceClose[1].length >= fence.length
        ) fence = null;
        sourceOffset += line.length + (i < lines.length - 1 ? 1 : 0);
        continue;
      }

      var fenceOpen = /^ {0,3}(`{3,}|~{3,})(?:[^\n]*)$/.exec(line);
      if (fenceOpen) {
        fence = { character: fenceOpen[1].charAt(0), length: fenceOpen[1].length };
        if (!interactive) visible.push(line);
        sourceOffset += line.length + (i < lines.length - 1 ? 1 : 0);
        continue;
      }

      if (interactive) {
        if (/^ {0,3}:::[ \t]*$/.test(line)) {
          depth -= 1;
          if (depth <= 0) {
            interactive = false;
            interactiveStart = -1;
            depth = 0;
          }
        } else if (/^ {0,3}:::(?:details|card|chart|button|actions|grid)(?:[ \t]+[^\n]*)?[ \t]*$/.test(line)) {
          depth += 1;
        }
        sourceOffset += line.length + (i < lines.length - 1 ? 1 : 0);
        continue;
      }
      if (/^ {0,3}:::(?:details|card|chart|button|actions|grid)(?:[ \t]+[^\n]*)?[ \t]*$/.test(line)) {
        interactive = true;
        interactiveStart = sourceOffset;
        depth = 1;
        sourceOffset += line.length + (i < lines.length - 1 ? 1 : 0);
        continue;
      }
      visible.push(line);
      sourceOffset += line.length + (i < lines.length - 1 ? 1 : 0);
    }
    return {
      normalizedSource: source,
      visible: visible.join("\n"),
      openInteractiveStart: interactive ? interactiveStart : -1,
    };
  }

  function stripInteractiveBlocks(value) {
    return analyzeInteractiveBlocks(value).visible;
  }

  function renderUncached(source, opts) {
    var html = root.marked && typeof root.marked.parse === "function"
      ? root.marked.parse(source) : fallbackHtml(source, opts.fallback || "raw");
    return root.DOMPurify && typeof root.DOMPurify.sanitize === "function"
      ? root.DOMPurify.sanitize(html, opts.sanitizeOptions || {}) : html;
  }

  function render(value, options) {
    var opts = options || {}, source = String(value == null ? "" : value);
    var cacheKey = renderCache.key(source, opts);
    var cached = cacheKey === null ? undefined : renderCache.get(cacheKey);
    if (cached !== undefined) return cached;
    try {
      var output = renderUncached(source, opts);
      if (cacheKey !== null) renderCache.put(cacheKey, output);
      return output;
    } catch (error) {
      if (Object.prototype.hasOwnProperty.call(opts, "errorValue")) return opts.errorValue;
      return fallbackHtml(source, opts.errorFallback || opts.fallback || "raw");
    }
  }

  function sanitizeHtml(value, options) {
    var source = String(value == null ? "" : value);
    try {
      return root.DOMPurify && typeof root.DOMPurify.sanitize === "function"
        ? root.DOMPurify.sanitize(source, options || {})
        : source;
    } catch (error) {
      return source;
    }
  }

  function splitStableBlocks(value, previous) {
    var source = String(value == null ? "" : value);
    var prior = previous && typeof previous === "object" ? previous : null;
    var canReuse = !!(
      prior
      && typeof prior.source === "string"
      && typeof prior.stable === "string"
      && Array.isArray(prior.stableBlocks)
      && source.startsWith(prior.source)
      && source.startsWith(prior.stable)
    );
    var baseStable = canReuse ? prior.stable : "";
    var baseBlocks = canReuse ? prior.stableBlocks.slice() : [];
    var pendingSource = source.slice(baseStable.length);
    function pendingResult() {
      return { source: source, stable: baseStable, stableBlocks: baseBlocks, active: pendingSource };
    }
    if (!pendingSource || !root.marked || typeof root.marked.lexer !== "function") return pendingResult();
    try {
      var interactiveAnalysis = analyzeInteractiveBlocks(pendingSource);
      // Preserve the caller's exact source offsets. CRLF input is uncommon in
      // model deltas; keeping it as one active block is safer than slicing at
      // offsets from the normalized scanner.
      if (interactiveAnalysis.normalizedSource !== pendingSource) return pendingResult();
      var tokens = root.marked.lexer(pendingSource);
      if (!Array.isArray(tokens) || tokens.length < 2) return pendingResult();
      var rawParts = tokens.map(function (token) { return String(token && token.raw || ""); });
      var reconstructed = rawParts.join("");
      // A tokenizer extension that does not preserve `raw` cannot safely take
      // part in incremental rendering. Fall back to one active block rather
      // than splitting the source at a guessed character offset.
      if (reconstructed !== pendingSource) return pendingResult();
      var stableSlice = renderCache.stableSlice(tokens, rawParts, pendingSource, interactiveAnalysis.openInteractiveStart);
      if (!stableSlice) return pendingResult();
      var stableAddition = stableSlice.addition, stableTokens = stableSlice.tokens, stableLength = stableAddition.length;
      var stableBlocks = baseBlocks.slice();
      stableTokens.forEach(function (token) {
        var raw = String(token && token.raw || "");
        if (!raw) return;
        if (String(token.type || "") === "space" && stableBlocks.length) {
          stableBlocks[stableBlocks.length - 1] += raw;
        } else {
          stableBlocks.push(raw);
        }
      });
      var stable = baseStable + stableAddition;
      if (stableBlocks.join("") !== stable) return pendingResult();
      return {
        source: source,
        stable: stable,
        stableBlocks: stableBlocks,
        active: pendingSource.slice(stableLength),
      };
    } catch (error) {
      return pendingResult();
    }
  }

  var service = {
    escapeHtml: escapeHtml,
    render: render,
    renderRich: function (value, options) {
      var opts = options || {}, source = opts.interactive === false ? stripInteractiveBlocks(value) : value;
      return render(source, { fallback: "raw", sanitizeOptions: { ADD_ATTR: ["data-line", "data-language"] } });
    },
    sanitizeHtml: sanitizeHtml, splitStableBlocks: splitStableBlocks, stripInteractiveBlocks: stripInteractiveBlocks,
  };
  root.CyreneUI.markdown = root.CyreneUI.register("markdown", service);
})(window, function (root) {
  var MAX_ENTRIES = 512, MAX_CHARS = 4 * 1024 * 1024, MAX_ITEM = 128 * 1024;
  var cache = new Map(), totalChars = 0, envMarked = null, envPurify = null, envChart = null;
  function syncEnv() {
    var chart = root.CyreneUI ? root.CyreneUI.chartSpec : null;
    if (root.marked !== envMarked || root.DOMPurify !== envPurify || chart !== envChart) {
      cache.clear(); totalChars = 0; envMarked = root.marked; envPurify = root.DOMPurify; envChart = chart;
    }
  }
  function langFor(source) {
    if (source.indexOf(":::") < 0) return "";
    try {
      var i18n = root.CyreneUI && root.CyreneUI.has && root.CyreneUI.has("i18n") ? root.CyreneUI.require("i18n") : null;
      return i18n && typeof i18n.getLanguage === "function" ? String(i18n.getLanguage() || "") : "";
    } catch (e) { return ""; }
  }
  return {
    normalize: function (value) {
      var s = String(value == null ? "" : value);
      return s.indexOf("\r") >= 0 ? s.replace(/\r\n?/g, "\n") : s;
    },
    key: function (source, opts) {
      syncEnv();
      if (source.length > MAX_ITEM || Object.prototype.hasOwnProperty.call(opts, "errorValue")) return null;
      var sKey = "";
      if (opts.sanitizeOptions !== undefined) {
        try { sKey = JSON.stringify(opts.sanitizeOptions); } catch (e) { return null; }
        if (typeof sKey !== "string") return null;
      }
      return String(opts.fallback || "raw") + "\0" + String(opts.errorFallback || "") + "\0" + sKey + "\0" + langFor(source) + "\0" + source;
    },
    get: function (key) {
      if (!cache.has(key)) return undefined;
      var html = cache.get(key);
      cache.delete(key); cache.set(key, html);
      return html;
    },
    put: function (key, html) {
      if (typeof html !== "string" || html.length > MAX_ITEM) return;
      if (cache.has(key)) { totalChars -= cache.get(key).length; cache.delete(key); }
      cache.set(key, html); totalChars += html.length;
      while (cache.size > MAX_ENTRIES || totalChars > MAX_CHARS) {
        var oldest = cache.keys().next().value;
        if (oldest === undefined) break;
        totalChars -= cache.get(oldest).length; cache.delete(oldest);
      }
    },
    stableSlice: function (tokens, rawParts, pendingSource, openStart) {
      var lastIsSpace = String((tokens[tokens.length - 1] || {}).type || "") === "space";
      var naturalLen = lastIsSpace ? pendingSource.length : rawParts.slice(0, -1).reduce(function (a, b) { return a + b.length; }, 0);
      var len = openStart >= 0 ? Math.min(naturalLen, openStart) : naturalLen;
      if (len <= 0 || len > pendingSource.length) return null;
      var addition = pendingSource.slice(0, len);
      var stableTokens = len === naturalLen ? (lastIsSpace ? tokens : tokens.slice(0, -1)) : root.marked.lexer(addition);
      return { addition: addition, tokens: stableTokens };
    },
  };
});
