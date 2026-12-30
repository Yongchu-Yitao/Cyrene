// Singleflight lazy loaders for heavy optional browser vendors (ECharts, Leaflet, PDF.js).

var styleLoads = {};
var scriptLoads = {};
var preloadHints = {};
var pdfJsReadyPromise = null;

function preloadAsset(path, asType) {
  if (typeof document === "undefined" || !document.head) return;
  var href = versionedAsset(path);
  var base = path.split("?")[0];
  if (preloadHints[base]) return;
  preloadHints[base] = true;
  var existing = Array.from(document.querySelectorAll('link[rel="preload"]')).find(function (node) {
    var attr = String(node.getAttribute("href") || "");
    return attr === href || attr.split("?")[0] === base;
  });
  if (existing) return;
  var link = document.createElement("link");
  link.rel = "preload";
  link.as = asType;
  link.href = href;
  document.head.appendChild(link);
}

function assetRevisionQuery() {
  if (typeof document === "undefined") return "";
  try {
    var scripts = Array.from(document.scripts || []);
    var appScript = scripts.find(function (item) {
      var src = String(item && item.src || "");
      return src.indexOf("/compiled/app.js") !== -1 || src.indexOf("/compiled/workbench-chat.js") !== -1;
    });
    return appScript ? new URL(appScript.src, location.href).search : "";
  } catch (error) {
    return "";
  }
}

function versionedAsset(path) {
  var query = assetRevisionQuery();
  return query ? path + query : path;
}

function loadStylesheet(path) {
  if (typeof document === "undefined") return Promise.resolve();
  var href = versionedAsset(path);
  var base = path.split("?")[0];
  var existing = Array.from(document.querySelectorAll('link[rel="stylesheet"]')).find(function (node) {
    var attr = String(node.getAttribute("href") || "");
    return attr === href || attr.split("?")[0] === base;
  });
  if (existing && (existing.sheet || existing.dataset.cyreneLoaded === "1")) {
    return Promise.resolve();
  }
  if (styleLoads[base]) return styleLoads[base];
  styleLoads[base] = new Promise(function (resolve, reject) {
    var link = existing || document.createElement("link");
    link.rel = "stylesheet";
    link.href = href;
    function done() {
      link.dataset.cyreneLoaded = "1";
      resolve();
    }
    link.addEventListener("load", done, { once: true });
    link.addEventListener("error", function () {
      delete styleLoads[base];
      reject(new Error("Failed to load stylesheet: " + href));
    }, { once: true });
    if (!existing && document.head) document.head.appendChild(link);
  });
  return styleLoads[base];
}

function loadScript(path, isReady) {
  if (typeof document === "undefined") return Promise.resolve();
  try {
    if (typeof isReady === "function" && isReady()) return Promise.resolve();
  } catch (error) {}
  var src = versionedAsset(path);
  var base = path.split("?")[0];
  if (scriptLoads[base]) return scriptLoads[base];
  var existing = Array.from(document.querySelectorAll("script[src]")).find(function (node) {
    var attr = String(node.getAttribute("src") || "");
    return attr === src || attr.split("?")[0] === base;
  });
  scriptLoads[base] = new Promise(function (resolve, reject) {
    var script = existing || document.createElement("script");
    if (!existing) {
      script.src = src;
      script.async = true;
    }
    function finish() {
      if (typeof isReady !== "function" || isReady()) {
        resolve();
      } else {
        delete scriptLoads[base];
        reject(new Error("Script loaded without expected global: " + src));
      }
    }
    if (existing && existing.dataset.cyreneLoaded === "1") {
      finish();
      return;
    }
    script.addEventListener("load", function () {
      script.dataset.cyreneLoaded = "1";
      finish();
    }, { once: true });
    script.addEventListener("error", function () {
      delete scriptLoads[base];
      reject(new Error("Failed to load script: " + src));
    }, { once: true });
    if (!existing && document.head) document.head.appendChild(script);
  });
  return scriptLoads[base];
}

function ensureEcharts() {
  if (typeof window !== "undefined" && window.echarts && typeof window.echarts.init === "function") {
    return Promise.resolve(window.echarts);
  }
  return loadScript("echarts.min.js", function () {
    return typeof window !== "undefined" && window.echarts && typeof window.echarts.init === "function";
  }).then(function () {
    return typeof window !== "undefined" ? window.echarts : null;
  });
}

function ensureLeaflet() {
  if (typeof window !== "undefined" && window.L) {
    return Promise.resolve(window.L);
  }
  return Promise.all([
    loadStylesheet("leaflet.css"),
    loadScript("leaflet.js", function () {
      return typeof window !== "undefined" && Boolean(window.L);
    }),
  ]).then(function () {
    return typeof window !== "undefined" ? window.L : null;
  });
}

function ensurePdfJs() {
  if (typeof window !== "undefined" && window.pdfjsLib && window.pdfjsViewer) {
    if (window.pdfjsLib.GlobalWorkerOptions && !window.pdfjsLib.GlobalWorkerOptions.workerSrc) {
      window.pdfjsLib.GlobalWorkerOptions.workerSrc = "/static/app/pdfjs/pdf.worker.min.js" + assetRevisionQuery();
    }
    return Promise.resolve({ lib: window.pdfjsLib, viewer: window.pdfjsViewer });
  }
  if (pdfJsReadyPromise) return pdfJsReadyPromise;
  // Fetch pdf_viewer.js and the worker in parallel with pdf.min.js so cold
  // PDF opens do not pay a three-step sequential download waterfall.
  preloadAsset("pdfjs/pdf_viewer.js", "script");
  preloadAsset("pdfjs/pdf.worker.min.js", "script");
  pdfJsReadyPromise = Promise.all([
    loadStylesheet("pdfjs/pdf_viewer.css"),
    loadScript("pdfjs/pdf.min.js", function () {
      return typeof window !== "undefined" && Boolean(window.pdfjsLib);
    }),
  ]).then(function () {
    if (typeof window !== "undefined" && window.pdfjsLib && window.pdfjsLib.GlobalWorkerOptions) {
      window.pdfjsLib.GlobalWorkerOptions.workerSrc = "/static/app/pdfjs/pdf.worker.min.js" + assetRevisionQuery();
    }
    return loadScript("pdfjs/pdf_viewer.js", function () {
      return typeof window !== "undefined" && Boolean(window.pdfjsViewer);
    });
  }).then(function () {
    return typeof window !== "undefined"
      ? { lib: window.pdfjsLib, viewer: window.pdfjsViewer }
      : { lib: null, viewer: null };
  }).catch(function (error) {
    pdfJsReadyPromise = null;
    throw error;
  });
  return pdfJsReadyPromise;
}

if (
  typeof window !== "undefined"
  && window.CyreneUI
  && typeof window.CyreneUI.register === "function"
  && !window.CyreneUI.has("lazyAssets")
) {
  window.CyreneUI.lazyAssets = window.CyreneUI.register("lazyAssets", {
    assetRevisionQuery: assetRevisionQuery,
    ensureEcharts: ensureEcharts,
    ensureLeaflet: ensureLeaflet,
    ensurePdfJs: ensurePdfJs,
  });
}

export { assetRevisionQuery, ensureEcharts, ensureLeaflet, ensurePdfJs };
