import test from "node:test";
import assert from "node:assert/strict";
import {
  apcaContrast,
  parseCssColorRgb,
  pickReadableTextColor,
} from "./contrast.mjs";

test("parseCssColorRgb parses 6-digit hex, 3-digit hex, and rgb strings", () => {
  assert.deepEqual(parseCssColorRgb("#4d9a78"), { r: 77, g: 154, b: 120 });
  assert.deepEqual(parseCssColorRgb("#fff"), { r: 255, g: 255, b: 255 });
  assert.deepEqual(parseCssColorRgb("rgb(34, 197, 94)"), { r: 34, g: 197, b: 94 });
  assert.equal(parseCssColorRgb("invalid"), null);
});

test("apcaContrast matches APCA-W3 0.0.98G-4g reference values", () => {
  assert.ok(Math.abs(apcaContrast("#000000", "#ffffff") - 106.04) < 0.05);
  assert.ok(Math.abs(apcaContrast("#ffffff", "#000000") - (-107.88)) < 0.05);
  assert.ok(Math.abs(apcaContrast("#888888", "#ffffff") - 63.06) < 0.05);
  assert.ok(Math.abs(apcaContrast("#ffffff", "#888888") - (-68.54)) < 0.05);
  assert.equal(apcaContrast("#4378ff", "#4378ff"), 0);
});

test("pickReadableTextColor selects high-contrast ink using APCA perceptual contrast", () => {
  // Saturated mid-tone accents where WCAG 2.1 prematurely flipped to illegible dark ink
  assert.equal(pickReadableTextColor("#4378ff"), "#ffffff"); // Cyrene preset blue
  assert.equal(pickReadableTextColor("#8b5cf6"), "#ffffff"); // Cyrene preset purple
  assert.equal(pickReadableTextColor("#e5488b"), "#ffffff"); // Cyrene preset rose
  assert.equal(pickReadableTextColor("#4d9a78"), "#ffffff"); // Cyrene default light sage green
  assert.equal(pickReadableTextColor("#7c5ce8"), "#ffffff"); // Cyrene default dark violet
  assert.equal(pickReadableTextColor("#2563eb"), "#ffffff"); // Deep blue
  assert.equal(pickReadableTextColor("#3b82f6"), "#ffffff"); // Medium blue
  assert.equal(pickReadableTextColor("#dc2626"), "#ffffff"); // Crimson
  assert.equal(pickReadableTextColor("#111318"), "#ffffff"); // Charcoal

  // Genuinely bright accents switch to crisp dark ink
  assert.equal(pickReadableTextColor("#f4a93e"), "#111318"); // Cyrene preset amber
  assert.equal(pickReadableTextColor("#34b8a0"), "#111318"); // Cyrene preset teal
  assert.equal(pickReadableTextColor("#22c55e"), "#111318"); // Bright green
  assert.equal(pickReadableTextColor("#06b6d4"), "#111318"); // Bright cyan
  assert.equal(pickReadableTextColor("#f59e0b"), "#111318"); // Amber
  assert.equal(pickReadableTextColor("#38bdf8"), "#111318"); // Sky blue
  assert.equal(pickReadableTextColor("#eab308"), "#111318"); // Yellow
  assert.equal(pickReadableTextColor("#ffffff"), "#111318"); // White
});

test("pickReadableTextColor evaluates custom ink colors rather than hardcoded luminances", () => {
  // Using a medium gray as "darkText" drops below white on teal (#34b8a0),
  // whereas default dark charcoal (#111318) beats white.
  assert.equal(
    pickReadableTextColor("#34b8a0", { darkText: "#555555", lightText: "#ffffff" }),
    "#ffffff",
  );
  assert.equal(pickReadableTextColor("invalid", { lightText: "#fafafa" }), "#fafafa");
});

test("chosen text color always maximizes APCA perceptual contrast across presets and standard hues", () => {
  const palette = [
    "#4378ff", "#8b5cf6", "#e8796b", "#34b8a0", "#f4a93e", "#e5488b", "#6b8cff", "#a78bfa",
    "#4d9a78", "#7c5ce8", "#22c55e", "#06b6d4", "#f59e0b", "#38bdf8", "#f472b6", "#2563eb",
    "#dc2626", "#10b981", "#eab308", "#a855f7", "#14b8a6", "#f97316", "#1d4ed8",
  ];
  for (const hex of palette) {
    const picked = pickReadableTextColor(hex);
    const other = picked === "#111318" ? "#ffffff" : "#111318";
    const pickedLc = Math.abs(apcaContrast(picked, hex));
    const otherLc = Math.abs(apcaContrast(other, hex));
    assert.ok(
      pickedLc >= otherLc,
      `Expected ${picked} (${pickedLc.toFixed(1)}) >= ${other} (${otherLc.toFixed(1)}) on ${hex}`,
    );
    assert.ok(
      pickedLc >= 53,
      `Expected APCA |Lc| >= 53 for ${hex} with ${picked}, got ${pickedLc.toFixed(1)}`,
    );
  }
});
