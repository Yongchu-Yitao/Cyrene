// WCAG 2.1 relative-luminance contrast helpers for automatic black/white text on accent surfaces.

const DARK_INK = "#111318";
const LIGHT_INK = "#ffffff";
const DARK_INK_LUMINANCE = 0.0056;
const LIGHT_INK_LUMINANCE = 1.0;

export function parseCssColorRgb(value) {
  const raw = String(value || "").trim();
  const hex6 = raw.match(/^#([0-9a-f]{6})$/i);
  if (hex6) {
    return {
      r: parseInt(hex6[1].slice(0, 2), 16),
      g: parseInt(hex6[1].slice(2, 4), 16),
      b: parseInt(hex6[1].slice(4, 6), 16),
    };
  }
  const hex3 = raw.match(/^#([0-9a-f]{3})$/i);
  if (hex3) {
    return {
      r: parseInt(hex3[1][0] + hex3[1][0], 16),
      g: parseInt(hex3[1][1] + hex3[1][1], 16),
      b: parseInt(hex3[1][2] + hex3[1][2], 16),
    };
  }
  const rgb = raw.match(/^rgba?\(\s*(\d+(?:\.\d+)?)\s*[,\s]\s*(\d+(?:\.\d+)?)\s*[,\s]\s*(\d+(?:\.\d+)?)/i);
  if (rgb) {
    return {
      r: Math.max(0, Math.min(255, Math.round(Number(rgb[1])))),
      g: Math.max(0, Math.min(255, Math.round(Number(rgb[2])))),
      b: Math.max(0, Math.min(255, Math.round(Number(rgb[3])))),
    };
  }
  return null;
}

function srgbChannelToLinear(byte) {
  const s = Math.max(0, Math.min(255, Number(byte) || 0)) / 255;
  return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
}

export function relativeLuminance(rgb) {
  if (!rgb) return 0;
  return (
    0.2126 * srgbChannelToLinear(rgb.r)
    + 0.7152 * srgbChannelToLinear(rgb.g)
    + 0.0722 * srgbChannelToLinear(rgb.b)
  );
}

export function wcagContrastRatio(lumA, lumB) {
  const hi = Math.max(lumA, lumB);
  const lo = Math.min(lumA, lumB);
  return (hi + 0.05) / (lo + 0.05);
}

export function pickReadableTextColor(colorValue, options = {}) {
  const rgb = typeof colorValue === "object" && colorValue !== null
    ? colorValue
    : parseCssColorRgb(colorValue);
  const darkText = options.darkText || DARK_INK;
  const lightText = options.lightText || LIGHT_INK;
  if (!rgb) return lightText;
  const lum = relativeLuminance(rgb);
  const darkContrast = wcagContrastRatio(lum, DARK_INK_LUMINANCE);
  const lightContrast = wcagContrastRatio(lum, LIGHT_INK_LUMINANCE);
  return darkContrast >= lightContrast ? darkText : lightText;
}
