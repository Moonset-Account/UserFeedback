/**
 * src/downstream-sampler.js — INDEPENDENT downstream verification consumer.
 *
 * This module is the party allowed to read canvas pixels back to the CPU.
 * It never participates in synthesis: it only (a) calls getImageData on a
 * finished output canvas and (b) compares the observed bytes against the
 * DOM-free specification in model.js. It is used by the automated browser
 * tests and by the "下游采样核对" button in the app.
 */

import { expectedPixelAt, expectedOriginalPixel } from './model.js';

/**
 * Read every backing pixel of a canvas. This is a real canvas -> CPU readback
 * (w*h*4 bytes) and must only be called by downstream verification code.
 *
 * @param {HTMLCanvasElement} canvas
 * @param {{meter?: import('./readback-meter.js').ReadbackMeter|null, phase?: string}} [options]
 * @returns {{width:number,height:number,data:Uint8ClampedArray,byteLength:number}}
 */
export function sampleCanvas(canvas, options = {}) {
  const { meter = null, phase = 'downstream' } = options;
  const width = canvas.width;
  const height = canvas.height;
  const ctx = canvas.getContext('2d');
  const read = () => {
    const image = ctx.getImageData(0, 0, width, height);
    return { width, height, data: image.data, byteLength: image.data.byteLength };
  };
  return meter ? meter.phase(phase, read) : read();
}

/**
 * Compare a sampled output against the scene specification.
 *
 * Rules (from the task + public sample):
 *  - stamp-alpha 0 pixels must be exactly (0,0,0,0);
 *  - covered pixels keep the exact original base RGB (red 255,0,0 / blue
 *    0,0,255) — the black stamp must not darken/tint them;
 *  - output alpha is within `alphaTolerance` of the spec value (the sample
 *    requires |a - 128| <= 1).
 *
 * @returns {{ok:boolean,checked:number,mismatchCount:number,mismatches:Array,
 *            alphaMin:number,alphaMax:number,alphaHistogram:Map<number,number>,
 *            coveredCount:number,zeroCount:number}}
 */
export function verifyCrop(sample, scene, { alphaTolerance = 1, exactRgb = true, maxMismatches = 50 } = {}) {
  const { width, height, data } = sample;
  const mismatches = [];
  const alphaHistogram = new Map();
  let alphaMin = 255;
  let alphaMax = 0;
  let coveredCount = 0;
  let zeroCount = 0;

  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const i = (y * width + x) * 4;
      const actual = [data[i], data[i + 1], data[i + 2], data[i + 3]];
      const expected = expectedPixelAt(scene, x, y);
      const problems = [];

      if (expected[3] === 0) {
        zeroCount += 1;
        if (actual[0] !== 0 || actual[1] !== 0 || actual[2] !== 0 || actual[3] !== 0) {
          problems.push(`expected RGBA(0,0,0,0), got RGBA(${actual.join(',')})`);
        }
      } else {
        coveredCount += 1;
        alphaMin = Math.min(alphaMin, actual[3]);
        alphaMax = Math.max(alphaMax, actual[3]);
        alphaHistogram.set(actual[3], (alphaHistogram.get(actual[3]) ?? 0) + 1);
        if (exactRgb && (actual[0] !== expected[0] || actual[1] !== expected[1] || actual[2] !== expected[2])) {
          problems.push(`RGB expected (${expected[0]},${expected[1]},${expected[2]}), got (${actual[0]},${actual[1]},${actual[2]})`);
        }
        if (Math.abs(actual[3] - expected[3]) > alphaTolerance) {
          problems.push(`alpha expected ~${expected[3]} (tolerance ${alphaTolerance}), got ${actual[3]}`);
        }
      }

      if (problems.length > 0 && mismatches.length < maxMismatches) {
        mismatches.push({ x, y, actual, expected, problems });
      }
    }
  }

  const mismatchCount = countMismatches(sample, scene, alphaTolerance, exactRgb);
  return {
    ok: mismatchCount === 0,
    checked: width * height,
    mismatchCount,
    mismatches,
    alphaMin: coveredCount ? alphaMin : null,
    alphaMax: coveredCount ? alphaMax : null,
    alphaHistogram: Object.fromEntries([...alphaHistogram.entries()].sort((a, b) => a[0] - b[0])),
    coveredCount,
    zeroCount,
  };
}

/** Verify a sampled frame is exactly the pristine original base stripe. */
export function verifyOriginal(sample, scene) {
  const { width, height, data } = sample;
  const mismatches = [];
  let mismatchCount = 0;
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const i = (y * width + x) * 4;
      const actual = [data[i], data[i + 1], data[i + 2], data[i + 3]];
      const expected = expectedOriginalPixel(scene, x, y);
      if (actual[0] !== expected[0] || actual[1] !== expected[1] || actual[2] !== expected[2] || actual[3] !== expected[3]) {
        mismatchCount += 1;
        if (mismatches.length < 50) mismatches.push({ x, y, actual, expected });
      }
    }
  }
  return { ok: mismatchCount === 0, checked: width * height, mismatchCount, mismatches };
}

/** Byte-for-byte equality of two sampled frames. */
export function samplesEqual(a, b) {
  if (a.width !== b.width || a.height !== b.height || a.data.length !== b.data.length) return false;
  for (let i = 0; i < a.data.length; i += 1) {
    if (a.data[i] !== b.data[i]) return false;
  }
  return true;
}

function countMismatches(sample, scene, alphaTolerance, exactRgb) {
  const { width, height, data } = sample;
  let count = 0;
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const i = (y * width + x) * 4;
      const a = [data[i], data[i + 1], data[i + 2], data[i + 3]];
      const e = expectedPixelAt(scene, x, y);
      let bad = false;
      if (e[3] === 0) {
        bad = a[0] !== 0 || a[1] !== 0 || a[2] !== 0 || a[3] !== 0;
      } else {
        if (exactRgb && (a[0] !== e[0] || a[1] !== e[1] || a[2] !== e[2])) bad = true;
        if (Math.abs(a[3] - e[3]) > alphaTolerance) bad = true;
      }
      if (bad) count += 1;
    }
  }
  return count;
}
