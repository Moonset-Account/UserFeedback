/**
 * 核心用例集合：Node 套件与浏览器套件共用，保证两边执行同一批断言。
 * 覆盖：题面样本 A 的精确数字、45 块平移顺序泛化、缺陷基线复现、
 * 空/单块/全量换版/多轮交替/极端取值/损坏检测/版本隔离/并发合并/性能。
 */

import { ok, eq, sameBytes } from '../core/harness.js';
import {
  TILE_BYTE_LENGTH,
  makeTileBytes,
  inspectTile,
  bytesEqual,
  tileKey,
} from '../core/tiles.js';
import {
  SCENARIOS,
  getScenario,
  rowMajorOrder,
  pannedScanOrder,
  computeBudget,
  flattenRequests,
} from '../core/scenarios.js';
import { InMemoryTileSource } from '../core/sources.js';
import { VersionedTileCache, CoordinateOnlyCache, NoCacheCache } from '../core/cache.js';
import { runScenario, verifyDisplayBytes } from '../core/runner.js';

/** 构造一个自定义三轮场景（便于边界用例）。 */
function makeCustomScenario({ id, cols, rows, roundVersions, tileByteLength = TILE_BYTE_LENGTH }) {
  const coords = rowMajorOrder(cols, rows);
  return {
    id,
    title: id,
    cols,
    rows,
    tileByteLength,
    rounds: roundVersions.map((versionFor, i) => ({
      name: `custom-round-${i}`,
      requests: coords.map((coord) => ({
        coord: { x: coord.x, y: coord.y },
        version: typeof versionFor === 'function' ? versionFor(coord, i) : versionFor,
      })),
    })),
  };
}

/** 确定性洗牌（Fisher–Yates + 固定种子），用于顺序无关性验证。 */
function seededShuffle(items, seed = 20261209) {
  const arr = [...items];
  let a = seed >>> 0;
  const rand = () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  for (let i = arr.length - 1; i > 0; i -= 1) {
    const j = Math.floor(rand() * (i + 1));
    [arr[i], arr[j]] = [arr[j], arr[i]];
  }
  return arr;
}

class DeferredSource {
  constructor() {
    this.fetchCalls = 0;
    this.bytesServed = 0;
    this.pending = [];
  }

  fetchTile(coord, version) {
    this.fetchCalls += 1;
    return new Promise((resolve) => {
      this.pending.push({ coord, version, resolve });
    });
  }

  resolveAll() {
    for (const p of this.pending) {
      const bytes = makeTileBytes(p.coord.x, p.coord.y, p.version);
      this.bytesServed += bytes.byteLength;
      p.resolve(bytes);
    }
    this.pending = [];
  }
}

export function registerCoreCases(h) {
  const sample32 = getScenario('tiles-32');
  const sample45 = getScenario('tiles-45-pan');

  /* ---------------- 题面样本 A：32 块三轮 ---------------- */

  h.group('A. 题面样本（32 块 / 三轮 / 中间轮 1/4 换版本）');

  h.test('A1 场景结构与题面数字完全一致', () => {
    eq(sample32.cols * sample32.rows, 32, '总块数 32');
    eq(sample32.rounds.length, 3, '三轮');
    eq(flattenRequests(sample32).length, 96, '三轮各看 32 块 = 96 次显示');
    eq(sample32.switchCount, 8, '中间轮换版本坐标数 = 32 的 1/4 = 8');
    for (const c of sample32.switchCoords) {
      ok(c.x === 3 || c.x === 4, `换版坐标应位于 x=3/4 两列，实际 x=${c.x}`);
      ok(c.y >= 0 && c.y < 4, '换版坐标行号在 0..3');
    }
    // 中间轮：恰好 8 个请求是 v2，其余 24 个 v1；第 1、3 轮全部 v1。
    const r1 = sample32.rounds[0].requests;
    const r2 = sample32.rounds[1].requests;
    const r3 = sample32.rounds[2].requests;
    eq(r1.every((q) => q.version === 1), true, '第1轮全部 v1');
    eq(r3.every((q) => q.version === 1), true, '第3轮全部 v1');
    eq(r2.filter((q) => q.version === 2).length, 8, '第2轮恰好 8 块 v2');
    eq(r2.filter((q) => q.version === 1).length, 24, '第2轮其余 24 块仍 v1');

    const budget = computeBudget(sample32);
    eq(budget.pairCount, 40, '不重复 (坐标,版本) = 32 个 v1 + 8 个 v2 = 40');
    eq(budget.byteLength, 40 * 64, '上限总字节 = 2560');
    eq(sample32.reference.coordinateOnlyBytes, 3072, '题面缺陷读数 3072');
  });

  h.test('A2 修复版缓存：每次显示逐字节对应当轮版本，且取数恰为 2560', async () => {
    const source = new InMemoryTileSource();
    const cache = new VersionedTileCache(source);
    const report = await runScenario(sample32, cache);

    eq(report.ok, true, '整体核验通过');
    eq(report.allByteExact, true, '96 次显示全部逐字节对应');
    eq(report.verifyFailures, 0, '无核验失败');
    eq(report.fetchedBytes, 2560, '从图源取回 2560 字节（= 40 个不重复对 × 64）');
    eq(report.budgetBytes, 2560, '题面上限 2560');
    eq(report.equalBudget, true, '取数恰好等于上限（无多余取回）');
    eq(report.withinBudget, true, '满足“最多为不重复坐标与版本总字节数”');
    eq(cache.stats.fetches, 40, '实际图源调用 40 次（32 + 8）');
    eq(cache.stats.hits, 56, '缓存命中 56 次（96 - 40）');
    eq(source.stats.fetchCalls, 40, '图源侧调用计数 40');
    eq(source.stats.bytesServed, 2560, '图源侧字节计数 2560');
    eq(cache.cachedBytes(), 2560, '缓存保留 40 份共 2560 字节');
  });

  h.test('A3 每个步骤的字节都与该轮版本的标准内容逐字节相同', async () => {
    const cache = new VersionedTileCache(new InMemoryTileSource());
    const report = await runScenario(sample32, cache);
    eq(report.steps.length, 96, '96 个步骤');
    for (const step of report.steps) {
      ok(step.byteExact, `步骤 #${step.index} ${step.coord.x},${step.coord.y} v${step.version} 字节不一致`);
      ok(step.headerMatches, `步骤 #${step.index} 头字段坐标/版本不匹配`);
      eq(step.bytesLength, 64, '每块 64 字节');
    }
    // 重点核对交替坐标：第2轮是 v2，第3轮同一坐标必须重新显示 v1 的字节。
    const switched = new Set(sample32.switchCoords.map((c) => tileKey(c, 0)));
    for (const c of sample32.switchCoords) {
      const r2Step = report.steps.find(
        (s) => s.roundIndex === 1 && s.coord.x === c.x && s.coord.y === c.y,
      );
      const r3Step = report.steps.find(
        (s) => s.roundIndex === 2 && s.coord.x === c.x && s.coord.y === c.y,
      );
      eq(r2Step.version, 2, '中间轮换版坐标显示 v2');
      eq(r3Step.version, 1, '缩回轮同一坐标显示 v1');
      const v1 = makeTileBytes(c.x, c.y, 1);
      const v2 = makeTileBytes(c.x, c.y, 2);
      const cachedV1 = cache.getCachedBytes(c, 1);
      const cachedV2 = cache.getCachedBytes(c, 2);
      sameBytes(cachedV1, v1, `(${c.x},${c.y}) v1 缓存内容`);
      sameBytes(cachedV2, v2, `(${c.x},${c.y}) v2 缓存内容`);
      ok(!bytesEqual(cachedV1, cachedV2), '新旧版本内容必须不同');
      void switched;
    }
  });

  h.test('A4 仅按坐标缓存的缺陷基线：画面正确但三轮读了 3072 字节', async () => {
    const source = new InMemoryTileSource();
    const cache = new CoordinateOnlyCache(source);
    const report = await runScenario(sample32, cache);

    // 题面：“画面内容是对的”
    eq(report.ok, true, '缺陷实现每次从图源拿到的仍是正确版本，显示内容正确');
    eq(report.allByteExact, true, '所有显示逐字节正确');
    // 题面：“三轮却从图源读了 3072 字节”
    eq(report.fetchedBytes, 3072, '缺陷基线取回 3072 字节（48 块 × 64）');
    eq(cache.stats.fetches, 48, '取回次数 = 32(首轮) + 8(中间新版) + 8(末轮旧版重取) = 48');
    eq(source.stats.bytesServed, 3072, '图源计数同为 3072');
    ok(report.fetchedBytes > report.budgetBytes, '缺陷读数超过不重复对上限 2560');
    // 末轮 8 个交替坐标的状态是 version-refetch（槽位曾被 v2 覆盖）。
    const refetchSteps = report.steps.filter((s) => s.roundIndex === 2 && s.status === 'version-refetch');
    eq(refetchSteps.length, 8, '第3轮 8 个坐标因槽位被覆盖而重取旧版');
  });

  h.test('A5 无缓存对照：96 次显示全部取回 = 6144 字节', async () => {
    const cache = new NoCacheCache(new InMemoryTileSource());
    const report = await runScenario(sample32, cache);
    eq(report.allByteExact, true, '内容仍全部正确');
    eq(report.fetchedBytes, 6144, '96 × 64 = 6144');
    eq(cache.stats.fetches, 96, '每次显示都调用图源');
  });

  h.test('A6 同一缓存再完整回放一轮：不增加任何图源字节', async () => {
    const cache = new VersionedTileCache(new InMemoryTileSource());
    const first = await runScenario(sample32, cache);
    eq(first.fetchedBytes, 2560, '首轮 2560');
    const second = await runScenario(sample32, cache);
    eq(second.fetchedBytes, 2560, '第二轮完整回放累计仍为 2560（全部命中）');
    eq(second.stats.requests, 192, '累计请求 192');
    eq(second.stats.fetches, 40, '累计图源调用仍为 40');
    eq(second.allByteExact, true, '重复回放仍逐字节正确');
  });

  /* ---------------- 泛化样本 B：45 块 + 平移访问顺序 ---------------- */

  h.group('B. 泛化样本（45 块 / 平移访问顺序）');

  h.test('B1 45 块场景结构与平移顺序是合法排列且三轮顺序不同', () => {
    eq(sample45.cols * sample45.rows, 45, '总块数 45');
    eq(flattenRequests(sample45).length, 135, '三轮 × 45 = 135');
    eq(sample45.switchCount, 12, '中间轮 12 块换版本');

    for (const round of sample45.rounds) {
      const keys = round.requests.map((q) => `${q.coord.x},${q.coord.y}`);
      eq(new Set(keys).size, 45, `${round.name} 恰好覆盖全部 45 个坐标（无重复无遗漏）`);
    }
    const orderKey = (round) => round.requests.map((q) => `${q.coord.x},${q.coord.y}`).join('|');
    const k1 = orderKey(sample45.rounds[0]);
    const k2 = orderKey(sample45.rounds[1]);
    const k3 = orderKey(sample45.rounds[2]);
    ok(k1 !== k2, '第2轮平移顺序与第1轮不同');
    ok(k2 !== k3, '第3轮平移顺序与第2轮不同');
    ok(k1 !== k3, '第3轮顺序与第1轮不同');

    // pannedScanOrder 单元性质：任意 pan/snake 都是排列。
    for (const pan of [0, 1, 4, 8, 9]) {
      for (const snake of [false, true]) {
        const o = pannedScanOrder(9, 5, pan, { snake });
        eq(o.length, 45, '平移扫描返回 45 项');
        eq(new Set(o.map((c) => `${c.x},${c.y}`)).size, 45, '平移扫描是排列');
      }
    }
    const budget = computeBudget(sample45);
    eq(budget.pairCount, 57, '不重复对 = 45 个 v1 + 12 个 v2 = 57');
    eq(budget.byteLength, 3648, '上限 = 57 × 64 = 3648');
  });

  h.test('B2 修复版在平移顺序下：取数恰为 3648 且全部逐字节正确', async () => {
    const cache = new VersionedTileCache(new InMemoryTileSource());
    const report = await runScenario(sample45, cache);
    eq(report.ok, true, '45 块场景核验通过');
    eq(report.allByteExact, true, '135 次显示全部逐字节对应轮次版本');
    eq(report.fetchedBytes, 3648, '取回 3648 字节');
    eq(report.equalBudget, true, '恰好等于不重复对总字节 3648');
    eq(cache.stats.fetches, 57, '图源调用 57 次');
    eq(cache.stats.hits, 78, '命中 78 次（135 - 57）');
  });

  h.test('B3 缺陷基线在 45 块平移顺序下读取 4416 字节', async () => {
    const cache = new CoordinateOnlyCache(new InMemoryTileSource());
    const report = await runScenario(sample45, cache);
    eq(report.allByteExact, true, '画面内容仍正确');
    eq(report.fetchedBytes, 4416, '(45 + 12 + 12) × 64 = 4416');
    eq(cache.stats.fetches, 69, '取回 69 次');
    ok(report.fetchedBytes > report.budgetBytes, '超出 3648 上限');
  });

  h.test('B4 访问顺序被随机打乱后，修复版取数仍等于去重上限', async () => {
    const flat = flattenRequests(sample45).map((s) => ({ coord: s.coord, version: s.version }));
    const shuffled = seededShuffle(flat, 42);
    eq(shuffled.length, 135, '打乱后仍为 135 次访问');
    const source = new InMemoryTileSource();
    const cache = new VersionedTileCache(source);
    let allExact = true;
    for (const req of shuffled) {
      const result = await cache.load(req.coord, req.version);
      const v = verifyDisplayBytes(result.bytes, req.coord, req.version);
      if (!v.byteExact) allExact = false;
    }
    eq(allExact, true, '乱序下每次显示仍逐字节正确');
    eq(cache.stats.bytesFromSource, 3648, '乱序不改变去重取数量 3648');
    eq(source.stats.fetchCalls, 57, '图源仍只被调用 57 次');
  });

  h.test('B5 两个内置场景都在 SCENARIOS 注册表中且引用数字自洽', () => {
    eq(SCENARIOS.length, 2, '内置两个场景');
    for (const s of SCENARIOS) {
      const b = computeBudget(s);
      eq(b.byteLength, s.reference.budgetBytes, `${s.id} 预算自洽`);
      eq(s.reference.versionedBytes, b.byteLength, `${s.id} 修复版数字自洽`);
      eq(
        s.reference.coordinateOnlyBytes,
        (s.cols * s.rows + 2 * s.switchCount) * TILE_BYTE_LENGTH,
        `${s.id} 基线数字公式自洽`,
      );
    }
  });

  /* ---------------- 边界条件 ---------------- */

  h.group('C. 边界条件');

  h.test('C1 空场景（0 块 / 0 请求）：0 字节、不报错、满足上限', async () => {
    const empty = { id: 'empty', title: 'empty', tileByteLength: 64, rounds: [] };
    const cache = new VersionedTileCache(new InMemoryTileSource());
    const report = await runScenario(empty, cache);
    eq(report.ok, true, '空场景通过');
    eq(report.steps.length, 0, '无步骤');
    eq(report.fetchedBytes, 0, '取回 0 字节');
    eq(report.budgetBytes, 0, '预算 0');
    eq(report.withinBudget, true, '0 ≤ 0');
  });

  h.test('C2 单块三轮同版本：只取回一次 64 字节，后两轮全命中', async () => {
    const one = makeCustomScenario({ id: 'one', cols: 1, rows: 1, roundVersions: [1, 1, 1] });
    const cache = new VersionedTileCache(new InMemoryTileSource());
    const report = await runScenario(one, cache);
    eq(report.allByteExact, true, '三次显示都正确');
    eq(report.fetchedBytes, 64, '仅 64 字节');
    eq(cache.stats.fetches, 1, '图源 1 次');
    eq(cache.stats.hits, 2, '后两次命中');
  });

  h.test('C3 极端情况：32 块在中间轮全部换版本', async () => {
    const allSwitch = makeCustomScenario({
      id: 'all-switch',
      cols: 8,
      rows: 4,
      roundVersions: [1, () => 2, 1],
    });
    const fixed = new VersionedTileCache(new InMemoryTileSource());
    const r1 = await runScenario(allSwitch, fixed);
    eq(r1.fetchedBytes, 4096, '64 个不重复对 × 64 = 4096');
    eq(r1.equalBudget, true, '恰好等于上限');
    eq(r1.allByteExact, true, '全部逐字节正确');

    const naive = new CoordinateOnlyCache(new InMemoryTileSource());
    const r2 = await runScenario(allSwitch, naive);
    eq(r2.fetchedBytes, 6144, '坐标单槽：32+32+32 = 96 次 × 64');
    eq(r2.allByteExact, true, '基线画面仍正确但重复取数');
  });

  h.test('C4 同一坐标四轮版本交替 v1→v2→v1→v2：两版本各取一次', async () => {
    const alt = makeCustomScenario({
      id: 'alternate',
      cols: 1,
      rows: 1,
      roundVersions: [1, 2, 1, 2],
    });
    const cache = new VersionedTileCache(new InMemoryTileSource());
    const report = await runScenario(alt, cache);
    eq(report.steps.map((s) => s.version).join(','), '1,2,1,2', '轮次版本序列');
    eq(report.allByteExact, true, '每次显示对应正确版本字节');
    eq(report.fetchedBytes, 128, '只有 v1、v2 两个不重复对 = 128');
    eq(cache.stats.fetches, 2, '图源调用 2 次');
    eq(cache.stats.hits, 2, '第3、4轮命中各自版本缓存');
  });

  h.test('C5 坐标/版本取到 Int16/UInt32 边界时编解码仍逐字节正确', () => {
    const cases = [
      [-3, -7, 1],
      [32767, 32767, 0xffffffff],
      [-32768, -32768, 0],
      [0, 0, 1],
    ];
    for (const [x, y, v] of cases) {
      const bytes = makeTileBytes(x, y, v);
      eq(bytes.length, 64, `(${x},${y},v${v}) 长度 64`);
      const info = inspectTile(bytes);
      eq(info.ok, true, `(${x},${y},v${v}) 头与 CRC 合法：${info.reasons.join(';')}`);
      eq(info.x, x, '解码 x');
      eq(info.y, y, '解码 y');
      eq(info.version, v >>> 0, '解码 version（无符号）');
    }
    // 不同 (坐标,版本) 内容互不相同
    const a = makeTileBytes(1, 1, 1);
    const b = makeTileBytes(1, 1, 2);
    const c = makeTileBytes(2, 1, 1);
    ok(!bytesEqual(a, b), '同坐标不同版本字节不同');
    ok(!bytesEqual(a, c), '不同坐标同版本字节不同');
  });

  h.test('C6 损坏/被篡改的块能被逐字节核验识别', () => {
    const good = makeTileBytes(5, 6, 1);
    const tampered = new Uint8Array(good);
    tampered[20] ^= 0xff; // 篡改 body
    const info = inspectTile(tampered);
    eq(info.ok, false, '篡改后 CRC 校验失败');
    const v = verifyDisplayBytes(tampered, { x: 5, y: 6 }, 1);
    eq(v.byteExact, false, '逐字节比对不通过');

    const truncated = good.subarray(0, 32);
    eq(inspectTile(truncated).ok, false, '截断块非法');
  });

  h.test('C7 同一坐标两版本在缓存中隔离，不会互相覆盖', async () => {
    const cache = new VersionedTileCache(new InMemoryTileSource());
    const r1 = await cache.load({ x: 9, y: 9 }, 1);
    const r2 = await cache.load({ x: 9, y: 9 }, 2);
    ok(!bytesEqual(r1.bytes, r2.bytes), '两次返回不同版本内容');
    eq(cache.size(), 2, '缓存中有两个 (坐标,版本) 条目');
    sameBytes(cache.getCachedBytes({ x: 9, y: 9 }, 1), makeTileBytes(9, 9, 1), 'v1 仍在');
    sameBytes(cache.getCachedBytes({ x: 9, y: 9 }, 2), makeTileBytes(9, 9, 2), 'v2 仍在');
    const again = await cache.load({ x: 9, y: 9 }, 1);
    eq(again.status, 'hit', '再次请求 v1 命中');
    sameBytes(again.bytes, r1.bytes, '命中返回同一内容');
  });

  h.test('C8 同一键的并发请求合并为一次图源取回', async () => {
    const source = new DeferredSource();
    const cache = new VersionedTileCache(source);
    const promises = Array.from({ length: 8 }, () => cache.load({ x: 0, y: 0 }, 1));
    // 等待所有请求都到达 in-flight
    await new Promise((r) => setTimeout(r, 10));
    eq(source.fetchCalls, 1, '并发同键只发起 1 次图源调用');
    source.resolveAll();
    const results = await Promise.all(promises);
    eq(results.length, 8, '8 个调用都返回');
    eq(source.fetchCalls, 1, '图源调用仍为 1');
    eq(source.bytesServed, 64, '图源只计 64 字节');
    const exact = results.every((r) => bytesEqual(r.bytes, makeTileBytes(0, 0, 1)));
    eq(exact, true, '所有并发调用拿到正确字节');
    eq(cache.stats.coalesced, 7, '7 个请求合并等待');
    eq(cache.stats.misses, 1, '只有 1 个 leader miss');
  });

  h.test('C9 不同键的并发请求各自取回一次', async () => {
    const source = new DeferredSource();
    const cache = new VersionedTileCache(source);
    const coords = Array.from({ length: 5 }, (_, i) => ({ x: i, y: 0 }));
    const promises = coords.map((c) => cache.load(c, 1));
    await new Promise((r) => setTimeout(r, 10));
    eq(source.fetchCalls, 5, '5 个不同键各发起 1 次');
    source.resolveAll();
    const results = await Promise.all(promises);
    eq(results.every((r) => r.status === 'miss'), true, '均为 miss');
    eq(source.bytesServed, 5 * 64, '共 320 字节');
  });

  /* ---------------- 性能 ---------------- */

  h.group('D. 性能（前端回放与核验开销）');

  h.test('D1 500 块 × 三轮、中间轮 125 块换版：字节最优且回放快速', async () => {
    const cols = 25;
    const rows = 20; // 500
    const switchSet = new Set();
    for (let y = 0; y < 5; y += 1) for (let x = 0; x < cols; x += 1) switchSet.add(`${x},${y}`); // 125
    const stress = makeCustomScenario({
      id: 'stress-500',
      cols,
      rows,
      roundVersions: [
        1,
        (c) => (switchSet.has(`${c.x},${c.y}`) ? 2 : 1),
        1,
      ],
    });
    const cache = new VersionedTileCache(new InMemoryTileSource());
    const started = Date.now();
    const report = await runScenario(stress, cache);
    const ms = Date.now() - started;
    eq(report.steps.length, 1500, '1500 次显示');
    eq(report.allByteExact, true, '全部逐字节正确');
    eq(report.fetchedBytes, (500 + 125) * 64, '625 个不重复对 × 64 = 40000 字节');
    eq(report.equalBudget, true, '字节数等于上限');
    ok(ms < 3000, `1500 步回放+CRC 核验耗时 ${ms}ms，应低于 3000ms`);
  });
}
