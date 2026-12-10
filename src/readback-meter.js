/**
 * src/readback-meter.js — observability for the "zero readback byte budget"
 * requirement.
 *
 * The synthesis engine (src/compositor.js) never calls a pixel-read API. This
 * meter installs defensive wrappers around every canvas->CPU pixel read path
 * and attributes each call to the active phase:
 *   - 'synthesis'  : code inside StampCropCompositor.render/renderOriginal
 *   - 'downstream' : the independent sampler reading the finished output
 *   - 'unattributed': anything else
 *
 * Tests assert that the 'synthesis' phase accumulates 0 calls and 0 bytes
 * across the 37x17 and larger rounds (including drag moves and resizes),
 * while the downstream phase reads real bytes and verifies them.
 *
 * Note: merely calling drawImage(canvas) is NOT a script-visible readback; it
 * stays inside the browser's raster/GPU pipeline and exposes no CPU bytes to
 * the script, so it is deliberately not instrumented.
 */

const PATCH_TARGETS = [
  {
    proto: () => globalThis.CanvasRenderingContext2D?.prototype,
    method: 'getImageData',
    bytes: (_self, args) => {
      const sw = Number(args[2]);
      const sh = Number(args[3]);
      return Number.isFinite(sw) && Number.isFinite(sh) ? Math.max(0, sw * sh * 4) : 0;
    },
  },
  {
    proto: () => globalThis.OffscreenCanvasRenderingContext2D?.prototype,
    method: 'getImageData',
    bytes: (_self, args) => {
      const sw = Number(args[2]);
      const sh = Number(args[3]);
      return Number.isFinite(sw) && Number.isFinite(sh) ? Math.max(0, sw * sh * 4) : 0;
    },
  },
  {
    proto: () => globalThis.WebGLRenderingContext?.prototype,
    method: 'readPixels',
    bytes: (_self, args) => {
      const w = Number(args[2]);
      const h = Number(args[3]);
      return Number.isFinite(w) && Number.isFinite(h) ? Math.max(0, w * h * 4) : 0;
    },
  },
  {
    proto: () => globalThis.WebGL2RenderingContext?.prototype,
    method: 'readPixels',
    bytes: (_self, args) => {
      const w = Number(args[2]);
      const h = Number(args[3]);
      return Number.isFinite(w) && Number.isFinite(h) ? Math.max(0, w * h * 4) : 0;
    },
  },
  {
    proto: () => globalThis.HTMLCanvasElement?.prototype,
    method: 'toDataURL',
    bytes: (self) => Number(self?.width) && Number(self?.height) ? self.width * self.height * 4 : 0,
  },
  {
    proto: () => globalThis.HTMLCanvasElement?.prototype,
    method: 'toBlob',
    bytes: (self) => Number(self?.width) && Number(self?.height) ? self.width * self.height * 4 : 0,
  },
];

export class ReadbackMeter {
  constructor() {
    this._stack = [];
    this._buckets = new Map(); // phase -> { calls, bytes, events: [] }
    this._patched = [];
    this.installed = false;
  }

  install() {
    if (this.installed) return this;
    for (const target of PATCH_TARGETS) {
      let proto;
      try {
        proto = target.proto();
      } catch {
        proto = null;
      }
      if (!proto || typeof proto[target.method] !== 'function') continue;
      const original = proto[target.method];
      const meter = this;
      const wrapped = function readbackWrapped(...args) {
        const top = meter._stack[meter._stack.length - 1];
        const phase = top ? top.name : 'unattributed';
        let bytes = 0;
        try {
          bytes = target.bytes(this, args) || 0;
        } catch {
          bytes = 0;
        }
        meter._record(phase, target.method, bytes);
        return original.apply(this, args);
      };
      proto[target.method] = wrapped;
      this._patched.push({ proto, method: target.method, original });
    }
    this.installed = true;
    return this;
  }

  uninstall() {
    for (const { proto, method, original } of this._patched) {
      try {
        proto[method] = original;
      } catch {
        /* ignore */
      }
    }
    this._patched = [];
    this.installed = false;
  }

  /** Run fn while every readback is attributed to `phase`. Returns fn result. */
  phase(name, fn) {
    const frame = { name };
    this._stack.push(frame);
    try {
      return fn();
    } finally {
      const idx = this._stack.lastIndexOf(frame);
      if (idx !== -1) this._stack.splice(idx, 1);
    }
  }

  _record(phase, method, bytes) {
    let bucket = this._buckets.get(phase);
    if (!bucket) {
      bucket = { calls: 0, bytes: 0, events: [] };
      this._buckets.set(phase, bucket);
    }
    bucket.calls += 1;
    bucket.bytes += bytes;
    if (bucket.events.length < 200) bucket.events.push({ method, bytes });
  }

  statsFor(phase) {
    const b = this._buckets.get(phase) ?? { calls: 0, bytes: 0, events: [] };
    return { phase, calls: b.calls, bytes: b.bytes, events: [...b.events] };
  }

  allStats() {
    return [...this._buckets.values()].map((b) => ({ calls: b.calls, bytes: b.bytes }));
  }

  get synthesis() {
    return this.statsFor('synthesis');
  }

  get downstream() {
    return this.statsFor('downstream');
  }

  get totalBytes() {
    let sum = 0;
    for (const b of this._buckets.values()) sum += b.bytes;
    return sum;
  }
}
