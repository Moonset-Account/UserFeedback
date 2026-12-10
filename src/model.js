/**
 * src/model.js — DOM-free specification model for the stamp-alpha crop task.
 *
 * The public sample (translated from the task statement):
 *   Input:  the base stripe is red on the left and blue on the right; a black
 *           mask covers the region except the two ends, with alpha 0.5.
 *   Output: both ends are RGBA (0,0,0,0); the interior keeps the original red
 *           or blue and its alpha is within 1 of 128.
 *
 * The crop semantics implemented by the compositor and checked by the
 * independent downstream sampler are:
 *   out.rgb = pristine base-stripe rgb (the black stamp colour is NEVER blended
 *             into the result);
 *   out.a   = base.a * stampAlpha / 255  (the base is opaque, so out.a is the
 *             stamp alpha);
 *   where the stamp alpha is 0 the whole pixel is (0,0,0,0).
 *
 * This module has no DOM dependency so the exact same rules run under
 * `node --test` and in the browser.
 */

export const SAMPLE_ALPHA_BYTE = 128; // round(0.5 * 255) === 128

/**
 * Build a scene descriptor.
 *
 * @param {number} width  frame width in backing pixels (e.g. 37)
 * @param {number} height frame height in backing pixels (e.g. 17)
 * @param {object} [overrides]
 * @param {number} [overrides.splitX] red columns are x < splitX, blue otherwise
 * @param {number} [overrides.endInset] uncovered columns kept at each end
 * @param {number} [overrides.stampX]
 * @param {number} [overrides.stampY]
 * @param {number} [overrides.stampW]
 * @param {number} [overrides.stampH]
 * @param {number} [overrides.alphaByte] stamp ink alpha in 0..255
 * @returns {{width:number,height:number,splitX:number,endInset:number,stamp:{x:number,y:number,w:number,h:number,alphaByte:number}}}
 */
export function createScene(width, height, overrides = {}) {
  const w = toInt(width, 'width');
  const h = toInt(height, 'height');
  if (w < 1 || h < 1) throw new RangeError(`frame size must be positive, got ${w}x${h}`);

  const splitX = overrides.splitX ?? Math.floor(w / 2);
  const endInset = overrides.endInset ?? defaultEndInset(w);

  const stamp = {
    x: overrides.stampX ?? endInset,
    y: overrides.stampY ?? 0,
    w: overrides.stampW ?? Math.max(1, w - 2 * endInset),
    h: overrides.stampH ?? h,
    alphaByte: clampByte(overrides.alphaByte ?? SAMPLE_ALPHA_BYTE),
  };

  return { width: w, height: h, splitX: toInt(splitX, 'splitX'), endInset: toInt(endInset, 'endInset'), stamp };
}

/** The canonical public-sample fixture at the minimum required frame 37x17. */
export function createSampleScene() {
  return createScene(37, 17, { splitX: 18, endInset: 2, alphaByte: SAMPLE_ALPHA_BYTE });
}

/** Default inset rule: 2px on the 37px sample, a small proportional margin on larger frames. */
export function defaultEndInset(width) {
  if (width === 37) return 2;
  return Math.max(2, Math.round(width * 0.02));
}

/**
 * Pristine two-colour base stripe at (x, y). The split is a hard vertical
 * boundary: pure red on the left, pure blue on the right, fully opaque.
 * y is accepted for a stable signature; the stripe is uniform along Y.
 * @returns {[number,number,number,number]} RGBA straight bytes
 */
export function backgroundColorAt(x, _y, scene) {
  if (x < scene.splitX) return [255, 0, 0, 255];
  return [0, 0, 255, 255];
}

/** Axis-aligned hard-rectangle containment in integer backing coordinates. */
export function rectContains(rect, x, y) {
  return x >= rect.x && y >= rect.y && x < rect.x + rect.w && y < rect.y + rect.h;
}

/** Stamp mask alpha byte at an output coordinate (hard rectangular stamp). */
export function stampAlphaAt(scene, x, y) {
  return rectContains(scene.stamp, x, y) ? scene.stamp.alphaByte : 0;
}

/**
 * Spec-expected output pixel for the alpha-crop operation.
 * @param {[number,number,number,number]} bg  pristine background RGBA
 * @param {number} maskAlphaByte             stamp alpha at this pixel (0..255)
 * @returns {[number,number,number,number]} expected straight RGBA
 */
export function expectedCropPixel(bg, maskAlphaByte) {
  const [br, bgc, bb, ba] = bg;
  const m = clampByte(maskAlphaByte);
  if (m === 0) return [0, 0, 0, 0]; // 完全透明处各通道清零
  const a = Math.round((ba * m) / 255);
  if (a <= 0) return [0, 0, 0, 0];
  // RGB stays the original base colour; the black stamp must not tint it.
  return [br, bgc, bb, a];
}

/** Expected output RGBA for a whole scene at coordinate (x, y). */
export function expectedPixelAt(scene, x, y) {
  return expectedCropPixel(backgroundColorAt(x, y, scene), stampAlphaAt(scene, x, y));
}

/** Expected RGBA of the pristine original frame (the recoverable source). */
export function expectedOriginalPixel(scene, x, y) {
  return backgroundColorAt(x, y, scene);
}

export function clampByte(v) {
  const n = Number(v);
  if (!Number.isFinite(n)) return 0;
  return Math.max(0, Math.min(255, Math.round(n)));
}

function toInt(v, name) {
  const n = Number(v);
  if (!Number.isInteger(n)) throw new TypeError(`${name} must be an integer, got ${String(v)}`);
  return n;
}

/** Deterministic drag-position sequence used by the readback-budget rounds. */
export function dragPositions() {
  return [
    { x: 0, y: 0 },
    { x: 4, y: 3 },
    { x: 12, y: 8 },
    { x: -6, y: -4 },
    { x: 31, y: 9 },
    { x: 200, y: 120 },
    { x: -40, y: 30 },
    { x: 10, y: 1 },
  ];
}
