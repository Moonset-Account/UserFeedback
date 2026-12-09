// suite.js — environment-agnostic assertion suite.
// Shared verbatim by the Node runner (test/node-runner.js) and the browser
// runner (test/browser.html). All inputs are synthetic, local modules only.

import { WasmEngine, CompilationBudgetError, MAX_TOTAL_COMPILATIONS } from "../src/wasm-engine.js";
import {
  GENERATIONS,
  GENERATION_BY_ID,
  buildFleetPlan,
  bootFleet,
  clampFleetSize,
  CalibratorSession,
  HIGH_READING_THRESHOLD,
  MIN_FLEET_SIZE,
  MAX_FLEET_SIZE,
} from "../src/calibrator.js";

export function createAssert() {
  const results = [];
  function check(name, fn) {
    try {
      const outcome = fn();
      if (outcome && typeof outcome.then === "function") {
        return outcome.then(
          () => results.push({ name, ok: true }),
          (err) => results.push({ name, ok: false, error: String(err && err.stack ? err.stack : err) }),
        );
      }
      results.push({ name, ok: true });
    } catch (err) {
      results.push({ name, ok: false, error: String(err && err.stack ? err.stack : err) });
    }
  }
  function eq(actual, expected, message) {
    const a = JSON.stringify(actual);
    const e = JSON.stringify(expected);
    if (a !== e) throw new Error(`${message ?? "equality"}: expected ${e}, got ${a}`);
  }
  function truthy(value, message) {
    if (!value) throw new Error(`${message ?? "truthy"}: got ${JSON.stringify(value)}`);
  }
  function rejects(promise, ErrorType, message) {
    return Promise.resolve(promise).then(
      () => {
        throw new Error(`${message ?? "rejection"}: promise resolved instead of rejecting`);
      },
      (err) => {
        if (ErrorType && !(err instanceof ErrorType)) {
          throw new Error(`${message}: rejected with ${err?.name ?? typeof err}, not ${ErrorType.name}`);
        }
      },
    );
  }
  return { results, check, eq, truthy, rejects };
}

// `deps` supplies generation bytes and a way to build modules/instances in
// the host environment. Node and browser each provide a small adapter.
export async function runSuite(deps) {
  const { eq, truthy, rejects, check, results } = createAssert();
  const { buildEngine, makeSession, boot, measure } = deps;

  // ---------- 1. Binary surface & factory readings ----------
  check("两代二进制均导出可变全局 g 与 get_g/set_g", async () => {
    for (const gen of GENERATIONS) {
      const engine = buildEngine();
      const session = await makeSession(engine, gen.id);
      const keys = Object.keys(session.instance.exports).sort();
      eq(keys, ["g", "get_g", "set_g"], `${gen.id} export list`);
      const descriptor = session.instance.exports.g;
      truthy(descriptor && typeof descriptor.value === "number", `${gen.id} g is a Global value`);
      eq(typeof session.instance.exports.get_g, "function", `${gen.id} get_g`);
      eq(typeof session.instance.exports.set_g, "function", `${gen.id} set_g`);
    }
  });

  check("出厂读数：G1 = 3，G2 = 17", async () => {
    const engine = buildEngine();
    const g1 = await makeSession(engine, "gen1");
    const g2 = await makeSession(engine, "gen2");
    eq(g1.read(), 3);
    eq(g2.read(), 17);
    eq(g1.exports.g.value, 3);
    eq(g2.exports.g.value, 17);
    truthy(g1.isFactoryReading && g2.isFactoryReading);
  });

  // ---------- 2. Normal read/write round trips ----------
  check("set_g 后 get_g 读回一致（90 以上现场读数）", async () => {
    const engine = buildEngine();
    const s = await makeSession(engine, "gen1");
    for (const v of [90, 91, 100, 2147483647]) {
      eq(s.write(v), v, `write ${v}`);
      eq(s.read(), v);
      eq(s.exports.g.value, v, "global g mirrors get_g");
    }
    truthy(s.isHighReading, "2147483647 >= 90 标记为高位读数");
    eq(s.writes.length, 4, "每次写入都有审计记录");
  });

  check("写入 90 以下（含 0、负数）可正常读回", async () => {
    const engine = buildEngine();
    const s = await makeSession(engine, "gen2");
    for (const v of [0, -1, -90, -2147483648, 89]) {
      eq(s.write(v), v, `write ${v}`);
      eq(s.isHighReading, false, `${v} 不是高位读数`);
    }
  });

  // ---------- 3. Boundary conditions: i32 wrap / ToInt32 ----------
  check("i32 边界：2^31 与 2^32-1 回绕", async () => {
    const engine = buildEngine();
    const s = await makeSession(engine, "gen1");
    eq(s.write(0x80000000), -2147483648, "2^31 -> -2^31");
    eq(s.write(0xffffffff), -1, "2^32-1 -> -1");
    eq(s.write(0x100000000), 0, "2^32 -> 0");
    eq(s.write(0x100000003), 3, "2^32+3 -> 3");
  });

  check("ToInt32：小数截断、非有限数归零", async () => {
    const engine = buildEngine();
    const s = await makeSession(engine, "gen2");
    eq(s.write(90.9), 90, "90.9 truncates toward zero -> 90 (达到高位阈值)");
    truthy(s.isHighReading);
    eq(s.write(-17.7), -17, "-17.7 -> -17");
    eq(s.write(Number.NaN), 0, "NaN -> 0");
    eq(s.write(Number.POSITIVE_INFINITY), 0, "+Infinity -> 0");
    eq(s.write(Number.NEGATIVE_INFINITY), 0, "-Infinity -> 0");
    eq(s.write(Number.MIN_SAFE_INTEGER), 0, "-(2^53-1) mod 2^32 -> 0");
    eq(s.write(Number.MAX_SAFE_INTEGER), -1, "2^53-1 mod 2^32 -> -1");
  });

  check("reset 恢复各自出厂读数", async () => {
    const engine = buildEngine();
    const g1 = await makeSession(engine, "gen1");
    const g2 = await makeSession(engine, "gen2");
    g1.write(120);
    g2.write(300);
    eq(g1.reset(), 3);
    eq(g2.reset(), 17);
  });

  // ---------- 4. Session isolation & panel re-entry semantics ----------
  check("同代多实例共享 Module 但 g 互相独立", async () => {
    const engine = buildEngine();
    const a = await makeSession(engine, "gen1");
    const b = await makeSession(engine, "gen1");
    a.write(95);
    eq(a.read(), 95);
    eq(b.read(), 3, "邻居仍是出厂值 3");
    b.write(120);
    eq(a.read(), 95, "写 b 不影响 a（切回面板读数保持）");
    eq(b.read(), 120);
    truthy(a.instance !== b.instance, "实例不同");
  });

  check("两代实例彼此独立且标签可立即辨认", async () => {
    const engine = buildEngine();
    const g1 = await makeSession(engine, "gen1");
    const g2 = await makeSession(engine, "gen2");
    eq(g1.generation.id, "gen1");
    eq(g2.generation.id, "gen2");
    g1.write(99);
    g2.write(150);
    eq(g1.read(), 99);
    eq(g2.read(), 150);
    eq((await makeSession(engine, "gen1")).read(), 3, "新 G1 实例仍是出厂 3");
    eq((await makeSession(engine, "gen2")).read(), 17, "新 G2 实例仍是出厂 17");
  });

  // ---------- 5. Compile-once-per-binary / cap of two ----------
  check("同一二进制并发请求只触发一次实际编译", async () => {
    const engine = buildEngine();
    const gen = GENERATION_BY_ID.get("gen1");
    const [s1, s2, s3, s4] = await Promise.all([
      makeSession(engine, gen.id),
      makeSession(engine, gen.id),
      makeSession(engine, gen.id),
      makeSession(engine, gen.id),
    ]);
    eq(engine.compilationCount, 1);
    eq(engine.compilationTargets, [gen.wasmPath]);
    eq(engine.instantiationCount, 4, "每台仪器独立实例化");
    truthy(new Set([s1, s2, s3, s4].map((s) => s.instance)).size === 4);
  });

  check("混用两代合计编译恰好两次，且每代一次", async () => {
    const engine = buildEngine();
    for (let i = 0; i < 6; i += 1) {
      await makeSession(engine, i % 2 === 0 ? "gen1" : "gen2");
    }
    eq(engine.compilationCount, 2);
    eq(engine.cachedKeys.sort(), GENERATIONS.map((g) => g.wasmPath).sort());
    eq(engine.instantiationCount, 6);
  });

  check("超出两个二进制身份触发编译预算错误", async () => {
    const engine = buildEngine({ maxTotalCompilations: 2, extraBytes: true });
    await engine.loadModule(GENERATIONS[0].wasmPath);
    await engine.loadModule(GENERATIONS[1].wasmPath);
    await rejects(
      engine.loadModule("wasm/imaginary-gen3.wasm"),
      CompilationBudgetError,
      "third binary identity must be rejected",
    );
    eq(engine.compilationCount, MAX_TOTAL_COMPILATIONS, "失败请求不增加编译计数");
  });

  check("缓存命中后切换面板零编译（命中事件被记录）", async () => {
    const engine = buildEngine();
    await makeSession(engine, "gen1");
    const hitsBefore = engine.events.count("module-cache-hit");
    await makeSession(engine, "gen1");
    await makeSession(engine, "gen1");
    eq(engine.compilationCount, 1);
    truthy(engine.events.count("module-cache-hit") >= hitsBefore + 2);
  });

  // ---------- 6. Fleet boot: page size 24–37, mixed generations ----------
  check("机群规模被夹在 24–37，边界输入安全", () => {
    eq(clampFleetSize(0), MIN_FLEET_SIZE);
    eq(clampFleetSize(10), MIN_FLEET_SIZE);
    eq(clampFleetSize(24), 24);
    eq(clampFleetSize(37), 37);
    eq(clampFleetSize(38), MAX_FLEET_SIZE);
    eq(clampFleetSize(999), MAX_FLEET_SIZE);
    eq(clampFleetSize("abc"), MIN_FLEET_SIZE);
  });

  check("24 台最小页：双代混合、各代出厂读数正确、仅两次编译", async () => {
    const { engine, sessions } = await boot(24);
    eq(sessions.length, 24);
    eq(engine.compilationCount, 2);
    eq(engine.instantiationCount, 24);
    const g1 = sessions.filter((s) => s.generation.id === "gen1");
    const g2 = sessions.filter((s) => s.generation.id === "gen2");
    truthy(g1.length > 0 && g2.length > 0, "两代同时存在");
    for (const s of sessions) {
      eq(s.read(), s.generation.factoryReading, `${s.serial} 出厂读数`);
    }
  });

  check("37 台最大页：仍仅两次编译，每台会话独立", async () => {
    const { engine, sessions } = await boot(37);
    eq(sessions.length, 37);
    eq(engine.compilationCount, 2);
    eq(new Set(sessions.map((s) => s.instance)).size, 37);
    sessions[0].write(91);
    sessions[10].write(333);
    sessions[36].write(90);
    eq(sessions[0].read(), 91);
    eq(sessions[10].read(), 333);
    eq(sessions[36].read(), 90);
    // 其余仪器读数不受影响。
    for (const [i, s] of sessions.entries()) {
      if (![0, 10, 36].includes(i)) eq(s.read(), s.generation.factoryReading);
    }
  });

  check("切走再切回：读数与会话写入历史保留", async () => {
    const { sessions } = await boot(25);
    const target = sessions[7];
    target.write(150);
    target.write(160);
    const snapshot = target.read();
    // 模拟用户在其他面板操作后切回。
    for (const s of sessions.slice(0, 5)) s.write(101);
    eq(target.read(), snapshot, "目标面板读数保持 160");
    eq(target.writes.length, 2, "写入历史保留");
    eq(target.writes.map((w) => w.after), [150, 160]);
  });

  check("同页同时存在原值与 >=90 改值（并发读写语义）", async () => {
    const { sessions } = await boot(30);
    const readers = sessions.filter((_, i) => i % 3 !== 0);
    const writers = sessions.filter((_, i) => i % 3 === 0);
    await Promise.all(
      writers.map((s, i) => Promise.resolve().then(() => s.write(90 + i))),
    );
    for (const s of writers) {
      truthy(s.read() >= HIGH_READING_THRESHOLD, `${s.serial} 高位`);
      truthy(s.isHighReading);
    }
    for (const s of readers) {
      eq(s.read(), s.generation.factoryReading, `${s.serial} 仍为原值`);
      truthy(!s.isHighReading);
    }
  });

  check("错误出厂读数的实例会被 CalibratorSession 拒绝", async () => {
    const engine = buildEngine();
    const gen = GENERATION_BY_ID.get("gen1");
    const instance = await engine.createInstance(gen.wasmPath);
    instance.exports.set_g(999); // 破坏出厂前提
    let threw = false;
    try {
      new CalibratorSession({ serial: "BAD-001", generation: gen, instance });
    } catch {
      threw = true;
    }
    truthy(threw, "非出厂初始值必须抛错");
  });

  // ---------- 7. Performance evidence ----------
  check("性能：37 台缓存路径编译次数=2，显著少于逐台编译", async () => {
    const stats = await measure(37);
    eq(stats.cachedCompilations, 2);
    eq(stats.naiveCompilations, 37);
    truthy(
      stats.cachedTotalMs <= stats.naiveTotalMs * 1.5 + 5,
      `缓存路径不慢于朴素路径的 1.5 倍（+容差）: ${stats.cachedTotalMs.toFixed(2)}ms vs ${stats.naiveTotalMs.toFixed(2)}ms`,
    );
    truthy(stats.cachedCompileMs <= stats.naiveCompileMs, "缓存路径编译耗时不高于朴素路径");
  });

  return { results, passed: results.filter((r) => r.ok).length, total: results.length };
}
