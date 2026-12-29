import test from "node:test";
import assert from "node:assert/strict";
import {
  parseCssColorRgb,
  pickReadableTextColor,
  relativeLuminance,
  wcagContrastRatio,
} from "./contrast.mjs";

test("parseCssColorRgb parses 6-digit hex, 3-digit hex, and rgb strings", () => {
  assert.deepEqual(parseCssColorRgb("#4d9a78"), { r: 77, g: 154, b: 120 });
  assert.deepEqual(parseCssColorRgb("#fff"), { r: 255, g: 255, b: 255 });
  assert.deepEqual(parseCssColorRgb("rgb(34, 197, 94)"), { r: 34, g: 197, b: 94 });
  assert.equal(parseCssColorRgb("invalid"), null);
});

test("pickReadableTextColor selects high-contrast ink using WCAG linear luminance", () => {
  // Light/bright accents where naive YIQ > 0.55 failed and produced illegible white text
  assert.equal(pickReadableTextColor("#4d9a78"), "#111318"); // Cyrene default light sage green
  assert.equal(pickReadableTextColor("#22c55e"), "#111318"); // Bright green
  assert.equal(pickReadableTextColor("#06b6d4"), "#111318"); // Bright cyan
  assert.equal(pickReadableTextColor("#f59e0b"), "#111318"); // Amber
  assert.equal(pickReadableTextColor("#38bdf8"), "#111318"); // Sky blue
  assert.equal(pickReadableTextColor("#f472b6"), "#111318"); // Pink

  // Deep/saturated dark accents keep crisp white text
  assert.equal(pickReadableTextColor("#7c5ce8"), "#ffffff"); // Cyrene default dark violet
  assert.equal(pickReadableTextColor("#2563eb"), "#ffffff"); // Deep blue
  assert.equal(pickReadableTextColor("#dc2626"), "#ffffff"); // Crimson
  assert.equal(pickReadableTextColor("#111318"), "#ffffff"); // Charcoal
});

test("chosen text color always yields at least WCAG AA 4.5:1 contrast across standard hues", () => {
  const palette = [
    "#4d9a78", "#7c5ce8", "#22c55e", "#06b6d4", "#f59e0b",
    "#38bdf8", "#f472b6", "#2563eb", "#dc2626", "#10b981",
    "#eab308", "#a855f7", "#14b8a6", "#f97316", "#1d4ed8",
  ];
  for (const hex of palette) {
    const picked = pickReadableTextColor(hex);
    const ratio = wcagContrastRatio(
      relativeLuminance(parseCssColorRgb(hex)),
      relativeLuminance(parseCssColorRgb(picked)),
    );
    assert.ok(ratio >= 4.5, `Expected >= 4.5:1 for ${hex} with ${picked}, got ${ratio.toFixed(2)}`);
  }
});
