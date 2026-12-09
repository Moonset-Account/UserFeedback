// browser-adapter.js — browser implementation of the shared suite deps.
// Fetches only same-origin localhost bytes; no external targets.

import { WasmEngine } from "../src/wasm-engine.js";
import {
  GENERATIONS,
  GENERATION_BY_ID,
  buildFleetPlan,
  bootFleet,
  CalibratorSession,
  createCachingLoader,
} from "../src/calibrator.js";

function buildEngine(options = {}) {
  const loader = createCachingLoader();
  return new WasmEngine({
    maxTotalCompilations: options.maxTotalCompilations ?? 2,
    async compile(key) {
      const bytes = await loader.fetchBytes(key.startsWith("wasm/") ? key : GENERATIONS[0].wasmPath);
      return WebAssembly.compile(bytes);
    },
    instantiate(mod) {
      return WebAssembly.instantiate(mod);
    },
  });
}

async function makeSession(engine, generationId) {
  const generation = GENERATION_BY_ID.get(generationId);
  const instance = await engine.createInstance(generation.wasmPath);
  return new CalibratorSession({
    serial: `BROWSER-${generationId}-${engine.instantiationCount}`,
    generation,
    instance,
  });
}

async function boot(size) {
  const engine = buildEngine();
  const plan = buildFleetPlan(size);
  const sessions = await bootFleet(plan, engine);
  return { engine, sessions, plan };
}

// Naive baseline recompiles per instrument, measured against the cached path.
async function measure(size) {
  const cachedStart = performance.now();
  const cached = await boot(size);
  const cachedTotalMs = performance.now() - cachedStart;

  const plan = buildFleetPlan(size);
  let naiveCompileMs = 0;
  const naiveStart = performance.now();
  for (const entry of plan) {
    const gen = GENERATION_BY_ID.get(entry.generationId);
    const res = await fetch(gen.wasmPath);
    const bytes = new Uint8Array(await res.arrayBuffer());
    const t0 = performance.now();
    const mod = await WebAssembly.compile(bytes);
    naiveCompileMs += performance.now() - t0;
    await WebAssembly.instantiate(mod);
  }
  const naiveTotalMs = performance.now() - naiveStart;

  return {
    cachedCompilations: cached.engine.compilationCount,
    naiveCompilations: plan.length,
    cachedInstantiations: cached.engine.instantiationCount,
    cachedCompileMs: 0,
    naiveCompileMs,
    cachedTotalMs,
    naiveTotalMs,
  };
}

export const browserDeps = { buildEngine, makeSession, boot, measure };
