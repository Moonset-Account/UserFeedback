/**
 * src/compositor.js — the synthesis engine for the stamp-alpha crop task.
 *
 * Pipeline for one round (all GPU/canvas-drawing operations, NO pixel read):
 *   1. Draw the IMMUTABLE pristine two-colour base stripe from an offscreen
 *      canvas onto the visible output. The source is never modified, so the
 *      original can always be restored.
 *   2. Set globalCompositeOperation = 'destination-in' and draw the black
 *      stamp mask (whose alpha channel is the crop) at the stamp position.
 *      destination-in keeps the destination RGB and multiplies its alpha by the
 *      source alpha: semi-transparent stamp pixels keep the original red/blue
 *      with alpha ~128; stamp-alpha-0 pixels become exactly (0,0,0,0).
 *   3. Reset compositing state.
 *
 * This module intentionally contains NO getImageData / readPixels / toDataURL /
 * toBlob calls. Pixel verification is performed by src/downstream-sampler.js,
 * a separate downstream consumer. A ReadbackMeter may be supplied to prove at
 * runtime that the 'synthesis' phase performs zero canvas->CPU readback bytes.
 */

import { buildRectMaskData } from './mask.js';
import { clampByte } from './model.js';

export class StampCropCompositor {
  /**
   * @param {HTMLCanvasElement} canvas visible output canvas
   * @param {import('./model.js').createScene extends never ? any : object} scene scene descriptor
   * @param {{meter?: import('./readback-meter.js').ReadbackMeter|null}} [options]
   */
  constructor(canvas, scene, options = {}) {
    if (!canvas || typeof canvas.getContext !== 'function') {
      throw new TypeError('StampCropCompositor requires a canvas element');
    }
    this.canvas = canvas;
    this.meter = options.meter ?? null;
    this.scene = cloneScene(scene);

    this.ctx = canvas.getContext('2d');
    if (!this.ctx) throw new Error('2D canvas context unavailable');

    // Pristine original base stripe — written once, only ever drawn FROM.
    this.backgroundCanvas = document.createElement('canvas');
    this.backgroundCtx = this.backgroundCanvas.getContext('2d');

    // Reusable stamp mask canvas, re-uploaded only when size/alpha change.
    this.maskCanvas = document.createElement('canvas');
    this.maskCtx = this.maskCanvas.getContext('2d');
    this._maskKey = '';

    this._syncOutputSize();
    this._paintBackground();
    this._syncMask();
    this.render();
  }

  /** Replace the whole scene (size, split, stamp) and re-render. */
  setScene(nextScene) {
    this.scene = cloneScene(nextScene);
    this._syncOutputSize();
    this._paintBackground();
    this._syncMask();
    return this.render();
  }

  /** Change frame dimensions; rebuilds the pristine base and re-renders. */
  setSize(width, height) {
    this.scene.width = Math.max(1, Math.floor(width));
    this.scene.height = Math.max(1, Math.floor(height));
    this.scene.splitX = Math.min(this.scene.splitX, this.scene.width);
    this._syncOutputSize();
    this._paintBackground();
    this._syncMask();
    return this.render();
  }

  /**
   * Merge stamp patch (position / size / alpha) and re-render. Position-only
   * moves reuse the uploaded mask; no pixel is ever read back.
   */
  setStamp(patch = {}) {
    const s = this.scene.stamp;
    if (patch.x !== undefined) s.x = Math.trunc(Number(patch.x));
    if (patch.y !== undefined) s.y = Math.trunc(Number(patch.y));
    if (patch.w !== undefined) s.w = Math.max(1, Math.floor(Number(patch.w)));
    if (patch.h !== undefined) s.h = Math.max(1, Math.floor(Number(patch.h)));
    if (patch.alphaByte !== undefined) s.alphaByte = clampByte(patch.alphaByte);
    this._syncMask();
    return this.render();
  }

  /** Current scene as a plain JSON-safe copy. */
  getScene() {
    return cloneScene(this.scene);
  }

  /**
   * Render the cropped composite for the current stamp.
   * @returns {void}
   */
  render() {
    const draw = () => {
      const { ctx, canvas, scene } = this;
      ctx.globalCompositeOperation = 'source-over';
      ctx.imageSmoothingEnabled = false;
      ctx.clearRect(0, 0, scene.width, scene.height);
      // Step 1: intact two-colour base.
      ctx.drawImage(this.backgroundCanvas, 0, 0, scene.width, scene.height);
      // Step 2: crop by the stamp alpha (black colour of mask is irrelevant).
      ctx.globalCompositeOperation = 'destination-in';
      ctx.drawImage(this.maskCanvas, scene.stamp.x, scene.stamp.y);
      // Step 3: restore default state for any external drawing.
      ctx.globalCompositeOperation = 'source-over';
      return canvas;
    };
    if (this.meter) return this.meter.phase('synthesis', draw);
    return draw();
  }

  /**
   * Restore/show the pristine original frame on the output canvas. This is the
   * "原图仍要能还原" path: it draws the immutable base canvas with no mask.
   */
  renderOriginal() {
    const draw = () => {
      const { ctx, scene } = this;
      ctx.globalCompositeOperation = 'source-over';
      ctx.imageSmoothingEnabled = false;
      ctx.clearRect(0, 0, scene.width, scene.height);
      ctx.drawImage(this.backgroundCanvas, 0, 0, scene.width, scene.height);
      return this.canvas;
    };
    if (this.meter) return this.meter.phase('synthesis', draw);
    return draw();
  }

  /** Release references (tests/app teardown). */
  dispose() {
    this.canvas = null;
    this.ctx = null;
    this.backgroundCanvas = null;
    this.backgroundCtx = null;
    this.maskCanvas = null;
    this.maskCtx = null;
  }

  _syncOutputSize() {
    const { width, height } = this.scene;
    if (this.canvas.width !== width) this.canvas.width = width;
    if (this.canvas.height !== height) this.canvas.height = height;
    // Assigning width/height resets context state; re-apply crisp sampling.
    this.ctx.imageSmoothingEnabled = false;
  }

  /** Paint the immutable left-red / right-blue base stripe exactly. */
  _paintBackground() {
    const { width, height, splitX } = this.scene;
    if (this.backgroundCanvas.width !== width) this.backgroundCanvas.width = width;
    if (this.backgroundCanvas.height !== height) this.backgroundCanvas.height = height;
    const bctx = this.backgroundCtx;
    bctx.imageSmoothingEnabled = false;
    bctx.globalCompositeOperation = 'source-over';
    bctx.clearRect(0, 0, width, height);
    bctx.fillStyle = '#ff0000';
    bctx.fillRect(0, 0, splitX, height);
    bctx.fillStyle = '#0000ff';
    bctx.fillRect(splitX, 0, width - splitX, height);
  }

  /** Upload the exact black-alpha mask pixels when geometry/alpha changes. */
  _syncMask() {
    const s = this.scene.stamp;
    const key = `${s.w}x${s.h}@${s.alphaByte}`;
    if (key === this._maskKey && this.maskCanvas.width === s.w && this.maskCanvas.height === s.h) {
      return;
    }
    this.maskCanvas.width = s.w;
    this.maskCanvas.height = s.h;
    const mask = buildRectMaskData(s.w, s.h, s.alphaByte);
    const imageData = new ImageData(mask.data, mask.width, mask.height);
    this.maskCtx.putImageData(imageData, 0, 0);
    this._maskKey = key;
  }
}

function cloneScene(scene) {
  return {
    width: scene.width,
    height: scene.height,
    splitX: scene.splitX,
    endInset: scene.endInset ?? 0,
    stamp: { ...scene.stamp },
  };
}
