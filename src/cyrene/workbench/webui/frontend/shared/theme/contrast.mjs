// APCA (W3 0.0.98G-4g) perceptual lightness contrast helpers for automatic black/white text on accent surfaces.

const DARK_INK = "#111318";
const LIGHT_INK = "#ffffff";
const DARK_INK_RGB = { r: 17, g: 19, b: 24 };
const LIGHT_INK_RGB = { r: 255, g: 255, b: 255 };

// APCA-W3 0.0.98G-4g constants
const APCA_TRC = 2.4;
const APCA_R_COEFF = 0.2126729;
const APCA_G_COEFF = 0.7151522;
const APCA_B_COEFF = 0.0721750;
const APCA_BLK_THRS = 0.022;
const APCA_BLK_CLAMP = 1.414;
const APCA_DELTA_Y_MIN = 0.0005;
const APCA_NORM_BG = 0.56;
const APCA_NORM_TXT = 0.57;
const APCA_REV_BG = 0.65;
const APCA_REV_TXT = 0.62;
const APCA_SCALE = 1.14;
const APCA_LO_CLIP = 0.1;
const APCA_LO_OFFSET = 0.027;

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

function resolveRgb(value) {
  if (typeof value === "object" && value !== null) {
    return value;
  }
  return parseCssColorRgb(value);
}

function apcaChannel(byte) {
  const s = Math.max(0, Math.min(255, Number(byte) || 0)) / 255;
  return Math.pow(s, APCA_TRC);
}

function softClampBlack(y) {
  return y >= APCA_BLK_THRS ? y : y + Math.pow(APCA_BLK_THRS - y, APCA_BLK_CLAMP);
}

export function apcaLuminance(rgb) {
  if (!rgb) return 0;
  return (
    APCA_R_COEFF * apcaChannel(rgb.r)
    + APCA_G_COEFF * apcaChannel(rgb.g)
    + APCA_B_COEFF * apcaChannel(rgb.b)
  );
}

export function apcaContrast(textColor, bgColor) {
  const textRgb = resolveRgb(textColor);
  const bgRgb = resolveRgb(bgColor);
  if (!textRgb || !bgRgb) return 0;
  const txtY = softClampBlack(apcaLuminance(textRgb));
  const bgY = softClampBlack(apcaLuminance(bgRgb));
  if (Math.abs(bgY - txtY) < APCA_DELTA_Y_MIN) return 0;
  if (bgY > txtY) {
    const sapc = (Math.pow(bgY, APCA_NORM_BG) - Math.pow(txtY, APCA_NORM_TXT)) * APCA_SCALE;
    return sapc < APCA_LO_CLIP ? 0 : (sapc - APCA_LO_OFFSET) * 100;
  }
  const sapc = (Math.pow(bgY, APCA_REV_BG) - Math.pow(txtY, APCA_REV_TXT)) * APCA_SCALE;
  return sapc > -APCA_LO_CLIP ? 0 : (sapc + APCA_LO_OFFSET) * 100;
}

export function pickReadableTextColor(colorValue, options = {}) {
  const bgRgb = resolveRgb(colorValue);
  const darkText = options.darkText || DARK_INK;
  const lightText = options.lightText || LIGHT_INK;
  if (!bgRgb) return lightText;
  const darkRgb = resolveRgb(darkText) || DARK_INK_RGB;
  const lightRgb = resolveRgb(lightText) || LIGHT_INK_RGB;
  const darkContrast = Math.abs(apcaContrast(darkRgb, bgRgb));
  const lightContrast = Math.abs(apcaContrast(lightRgb, bgRgb));
  return darkContrast > lightContrast ? darkText : lightText;
}
