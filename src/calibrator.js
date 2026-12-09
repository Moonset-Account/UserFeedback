// calibrator.js
// Domain model for the two calibrator generations.
//
// Both generations expose the same writable i32 global named `g`, differing
// only in the factory reading. Each physical instrument owns an independent
// WebAssembly.Instance, so switching panels never mutates another session.

export const GENERATIONS = [
  {
    id: "gen1",
    label: "第一代 G1",
    short: "G1",
    factoryReading: 3,
    wasmPath: "wasm/calibrator-gen1.wasm",
    accent: "gen1",
  },
  {
    id: "gen2",
    label: "第二代 G2",
    short: "G2",
    factoryReading: 17,
    wasmPath: "wasm/calibrator-gen2.wasm",
    accent: "gen2",
  },
];

export const GENERATION_BY_ID = new Map(GENERATIONS.map((g) => [g.id, g]));

// Field requirement: a page carries 24–37 instruments.
export const MIN_FLEET_SIZE = 24;
export const MAX_FLEET_SIZE = 37;
// A reading written on site is "above 90" (>= 90 marks a modified high value).
export const HIGH_READING_THRESHOLD = 90;

export function clampFleetSize(n) {
  const value = Number.parseInt(n, 10);
  if (!Number.isFinite(value)) return MIN_FLEET_SIZE;
  return Math.min(MAX_FLEET_SIZE, Math.max(MIN_FLEET_SIZE, value));
}

// Deterministic-ish mixed plan that always contains both generations when
// possible, while keeping the actual byte layout under local control.
export function buildFleetPlan(size) {
  const total = clampFleetSize(size);
  const plan = [];
  for (let i = 0; i < total; i += 1) {
    plan.push({
      index: i,
      serial: `CAL-${String(i + 1).padStart(3, "0")}`,
      generationId: i % 2 === 0 ? "gen1" : "gen2",
    });
  }
  return plan;
}

// A byte cache shared by every instrument: each binary URL is fetched once.
export function createCachingLoader(fetchImpl = globalThis.fetch?.bind(globalThis)) {
  const bytesCache = new Map();
  return {
    async fetchBytes(url) {
      const hit = bytesCache.get(url);
      if (hit) return hit;
      const promise = Promise.resolve(fetchImpl(url)).then(async (res) => {
        if (!res.ok) throw new Error(`Failed to fetch ${url}: HTTP ${res.status}`);
        const buf = await res.arrayBuffer();
        return new Uint8Array(buf);
      });
      bytesCache.set(url, promise);
      return promise;
    },
    get cachedUrls() {
      return [...bytesCache.keys()];
    },
  };
}

// Browser wiring: prefer compileStreaming when a real Response is available,
// fall back to compile(bytes) so the identical engine also runs under Node.
export function createBrowserWasmHooks(loader) {
  const hasStreaming =
    typeof WebAssembly !== "undefined" && typeof WebAssembly.compileStreaming === "function";
  return {
    async compile(url) {
      if (hasStreaming && typeof Response !== "undefined") {
        const res = await fetch(url);
        if (!res.ok) throw new Error(`Failed to fetch ${url}: HTTP ${res.status}`);
        return WebAssembly.compileStreaming(res);
      }
      const bytes = await loader.fetchBytes(url);
      return WebAssembly.compile(bytes);
    },
    instantiate(mod) {
      return WebAssembly.instantiate(mod);
    },
  };
}

// One session per instrument. The session wraps its own Wasm instance and
// records the history of writes so panel re-entry can prove state retention.
export class CalibratorSession {
  constructor({ serial, generation, instance }) {
    this.serial = serial;
    this.generation = generation;
    this.instance = instance;
    this.exports = instance.exports;
    this.writes = [];
    if (typeof this.exports.get_g !== "function" || typeof this.exports.set_g !== "function") {
      throw new Error(`${serial}: wasm module is missing get_g / set_g exports`);
    }
    if (this.read() !== generation.factoryReading) {
      throw new Error(
        `${serial}: factory reading mismatch, expected ${generation.factoryReading}, got ${this.read()}`,
      );
    }
  }

  read() {
    return this.exports.get_g();
  }

  write(value) {
    const before = this.read();
    // set_g performs the standard WebAssembly ToInt32 / i32 wrap conversion.
    this.exports.set_g(value);
    const after = this.read();
    this.writes.push({ before, after, requested: value, t: Date.now() });
    return after;
  }

  reset() {
    return this.write(this.generation.factoryReading);
  }

  get isHighReading() {
    return this.read() >= HIGH_READING_THRESHOLD;
  }

  get isFactoryReading() {
    return this.read() === this.generation.factoryReading;
  }
}

// Boot a whole page of instruments. `engine` guarantees one real compile per
// binary regardless of how many sessions request it.
export async function bootFleet(plan, engine) {
  const sessions = new Array(plan.length);
  await Promise.all(
    plan.map(async (entry, i) => {
      const generation = GENERATION_BY_ID.get(entry.generationId);
      if (!generation) throw new Error(`Unknown generation: ${entry.generationId}`);
      const instance = await engine.createInstance(generation.wasmPath);
      sessions[i] = new CalibratorSession({
        serial: entry.serial,
        generation,
        instance,
      });
    }),
  );
  return sessions;
}
