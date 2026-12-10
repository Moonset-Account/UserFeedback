/**
 * src/mask.js — deterministic stamp-mask pixel authoring.
 *
 * The stamp is a BLACK mask whose ALPHA channel carries the crop shape.
 * We author the exact RGBA bytes ourselves with a typed array and upload them
 * via putImageData (a CPU -> GPU/upload write, never a canvas -> CPU read).
 * This makes the mask alpha byte exactly the value in the scene model, which
 * keeps the 37x17 sample check deterministic (alpha 128, not an arbitrary
 * globalAlpha rasterisation rounding).
 */

/**
 * Build a hard rectangular black mask.
 * @param {number} width  mask width in px (stamp width)
 * @param {number} height mask height in px (stamp height)
 * @param {number} alphaByte ink alpha for every covered pixel, 0..255
 * @returns {{width:number,height:number,data:Uint8ClampedArray}} RGBA bytes
 */
export function buildRectMaskData(width, height, alphaByte) {
  const w = Math.max(1, Math.floor(width));
  const h = Math.max(1, Math.floor(height));
  const a = Math.max(0, Math.min(255, Math.round(Number(alphaByte) || 0)));
  const data = new Uint8ClampedArray(w * h * 4);
  for (let i = 0; i < w * h; i += 1) {
    const o = i * 4;
    data[o] = 0; // black stamp colour (ignored by destination-in; alpha is the mask)
    data[o + 1] = 0;
    data[o + 2] = 0;
    data[o + 3] = a;
  }
  return { width: w, height: h, data };
}
