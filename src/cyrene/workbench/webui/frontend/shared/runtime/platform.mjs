// Shared host platform & motion capability helpers (single source of truth).

function inferPlatform() {
  if (typeof window !== "undefined" && window.cyrene && window.cyrene.platform) {
    return String(window.cyrene.platform);
  }
  if (typeof document !== "undefined" && document.documentElement) {
    var ds = document.documentElement.dataset && document.documentElement.dataset.platform;
    if (ds && ds !== "web") return String(ds);
  }
  var nav = typeof navigator !== "undefined" ? navigator : null;
  var uaPlatform = nav && nav.userAgentData && nav.userAgentData.platform;
  var source = String(uaPlatform || (nav && (nav.platform || nav.userAgent)) || "");
  if (/mac|iphone|ipad|ipod/i.test(source)) return "darwin";
  if (/win/i.test(source)) return "win32";
  if (/linux/i.test(source)) return "linux";
  return "web";
}

function isMacPlatform() {
  return inferPlatform() === "darwin";
}

function isReducedMotion() {
  return Boolean(
    typeof window !== "undefined"
    && window.matchMedia
    && window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

export { inferPlatform, isMacPlatform, isReducedMotion }
