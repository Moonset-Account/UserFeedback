// node-runner.js — Node adapter for the shared suite. No network access:
// Wasm bytes are read from the local generated files only.

import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { WasmEngine } from "../src/wasm-engine.js";
import {
  GENERATIONS,
  GENERATION_BY_ID,
  buildFleetPlan,
  bootFleet,
  CalibratorSession,
} from "../src/calibrator.js";
import { runSuite } from "./suite.js";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const bytesCache = new Map();

async function localBytes(key) {
  if (bytesCache.has(key)) return bytesCache.get(key);
  const abs = path.join(ROOT, key);
  const promise = readFile(abs).then((buf) => new Uint8Array(buf));
  bytesCache.set(key, promise);
  return promise;
}

function buildEngine(options = {}) {
  const compileMs = { value: 0 };
  const engine = new WasmEngine({
    maxTotalCompilations: options.maxTotalCompilations ?? 2,
    async compile(key) {
      // Test-only third identity reuses gen1 bytes; the budget guard rejects
      // it before this callback is ever reached.
      const bytes = key.startsWith("wasm/")
        ? await localBytes(key)
        : await localBytes(GENERATIONS[0].wasmPath);
      const start = performance.now();
      const mod = await WebAssembly.compile(bytes);
      compileMs.value += performance.now() - start;
      return mod;
    },
    instantiate(mod) {
      return WebAssembly.instantiate(mod);
    },
  });
  engine._compileMs = compileMs;
  return engine;
}

async function makeSession(engine, generationId) {
  const generation = GENERATION_BY_ID.get(generationId);
  const instance = await engine.createInstance(generation.wasmPath);
  return new CalibratorSession({
    serial: `TEST-${generationId}-${engine.instantiationCount}`,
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

async function measure(size) {
  // Cached path: one compile per binary, N cheap instantiations.
  const cachedStart = performance.now();
  const cached = await boot(size);
  const cachedTotalMs = performance.now() - cachedStart;
  const cachedCompileMs = cached.engine._compileMs.value;

  // Naive path: recompiles the bytes for every instrument (the page-stall
  // pattern the requirement eliminates).
  const plan = buildFleetPlan(size);
  let naiveCompileMs = 0;
  const naiveStart = performance.now();
  for (const entry of plan) {
    const gen = GENERATION_BY_ID.get(entry.generationId);
    const bytes = await localBytes(gen.wasmPath);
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
    cachedCompileMs,
    naiveCompileMs,
    cachedTotalMs,
    naiveTotalMs,
  };
}

const summary = await runSuite({ buildEngine, makeSession, boot, measure });

const width = Math.max(...summary.results.map((r) => r.name.length), 10);
for (const r of summary.results) {
  console.log(`${r.ok ? "PASS" : "FAIL"}  ${r.name.padEnd(width)}`);
  if (!r.ok) console.log(`      ${r.error.split("\n").join("\n      ")}`);
}
console.log("\n--- 性能对照（37 台）---");
const stats = await measure(37);
console.log(
  `缓存路径: ${stats.cachedCompilations} 次编译 / ${stats.cachedInstantiations} 次实例化, ` +
    `编译耗时 ${stats.cachedCompileMs.toFixed(3)}ms, 总耗时 ${stats.cachedTotalMs.toFixed(3)}ms`,
);
console.log(
  `朴素路径: ${stats.naiveCompilations} 次编译, 编译耗时 ${stats.naiveCompileMs.toFixed(3)}ms, ` +
    `总耗时 ${stats.naiveTotalMs.toFixed(3)}ms`,
);

console.log(`\n${summary.passed}/${summary.total} passed`);
process.exitCode = summary.passed === summary.total ? 0 : 1;
