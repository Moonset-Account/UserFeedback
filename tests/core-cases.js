// 核心功能 + 正常/边界/性能/一致性用例。
// 同一套用例被 Node 运行器（tests/run-tests.mjs，fs 读样例）与
// 浏览器测试页（tests/browser-tests.html，fetch 读样例）复用，保证两边跑的是同一批真实断言。

import { encodeVlq, decodeVlq } from '../src/core/vlq.js';
import { createSourceMapConsumer, SourceMapFormatError } from '../src/core/source-map.js';
import { LocationMapCache } from '../src/core/location-cache.js';
import { enrichCard, replayBatch, LegacyCurrentVersionResolver, summarize } from '../src/core/enrich.js';

// 与 scripts/build-fixtures.mjs 中相同的 6 个合成生成热点（1-based）
const HOTSPOTS = [
  { line: 12, column: 3 },
  { line: 19, column: 18 },
  { line: 27, column: 7 },
  { line: 35, column: 11 },
  { line: 44, column: 5 },
  { line: 53, column: 22 },
];

const RELEASE_IDS_TWO = ['v1', 'v2'];
const RELEASE_IDS_THREE = ['v1', 'v2', 'v3'];

/**
 * @param {ReturnType<import('./harness.js').createHarness>} h
 * @param {{ loadJson: (relPath: string) => Promise<any>, delay?: number }} env
 */
export async function registerCoreTests(h, env) {
  const { test, ok, eq, deepEq, throws } = h;
  const loadJson = env.loadJson;

  // ---------- VLQ 编解码 ----------
  await test('VLQ：规范已知向量与往返一致', () => {
    eq(encodeVlq(0), 'A', '0 -> A');
    eq(encodeVlq(1), 'C', '+1 -> C');
    eq(encodeVlq(-1), 'D', '-1 -> D');
    eq(encodeVlq(2), 'E', '+2 -> E');
    eq(encodeVlq(-2), 'F', '-2 -> F');
    eq(encodeVlq(3), 'G', '+3 -> G');
    eq(encodeVlq(16), 'g', '+16 -> g');
    eq(encodeVlq(-16), 'h', '-16 -> h');
    eq(encodeVlq(32), 'gC', '+32 双字符');
    for (const v of [0, 1, -1, 2, -7, 123, -123, 123456, -987654, 2 ** 20]) {
      const encoded = encodeVlq(v);
      const decoded = decodeVlq(encoded, 0).value;
      eq(decoded, v, `VLQ 往返 ${v}（${encoded}）`);
    }
  });

  await test('VLQ：非法字符与截断序列必须报错', async () => {
    await throws(() => decodeVlq('@', 0), Error, '非法字符');
    await throws(() => decodeVlq('A', 1), Error, '越界结束');
  });

  // ---------- Source Map v3 解析语义（手写地图独立验证，不依赖合成生成器） ----------
  await test('Source Map：五字段段解析为 1-based 原始行列与名称', () => {
    const consumer = createSourceMapConsumer({
      version: 3,
      sources: ['a.js'],
      names: ['f'],
      mappings: 'AAAAA', // 全 0 增量 + nameIndex 0
    });
    const hit = consumer.resolve({ line: 1, column: 1 });
    eq(hit.source, 'a.js');
    eq(hit.line, 1);
    eq(hit.column, 1);
    eq(hit.name, 'f');
  });

  await test('Source Map：VLQ 增量与 1-based 换算正确（CAAC -> 2:2）', () => {
    const consumer = createSourceMapConsumer({ version: 3, sources: ['a.js'], mappings: 'CAAC' });
    const hit = consumer.resolve({ line: 1, column: 2 });
    eq(hit.line, 2, '原始行 1-based');
    eq(hit.column, 2, '原始列 1-based');
  });

  await test('Source Map：分号换行后原始行状态跨生成行累计、生成列每行重置', () => {
    const consumer = createSourceMapConsumer({ version: 3, sources: ['a.js'], mappings: 'AAAA;CAAC' });
    eq(consumer.resolve({ line: 1, column: 1 }).line, 1);
    const second = consumer.resolve({ line: 2, column: 2 });
    eq(second.line, 2);
    eq(second.column, 2);
  });

  await test('Source Map：同段行内二分查找“最近的前导段”', async () => {
    const consumer = createSourceMapConsumer({ version: 3, sources: ['a.js'], mappings: 'AAAC,EAAC' });
    eq(consumer.resolve({ line: 1, column: 1 }).column, 2, '列1 命中首段');
    eq(consumer.resolve({ line: 1, column: 2 }).column, 2, '列2 位于两段之间，取前导段');
    eq(consumer.resolve({ line: 1, column: 3 }).column, 3, '列3 精确命中第二段');
    await throws(() => consumer.resolve({ line: 1, column: 0 }), RangeError, '列 0 非法');
  });

  await test('Source Map：损坏/不支持的地图抛 SourceMapFormatError', async () => {
    await throws(() => createSourceMapConsumer({ version: 2, sources: [], mappings: '' }), SourceMapFormatError);
    await throws(() => createSourceMapConsumer({ version: 3, sources: [], mappings: '@@@@' }), SourceMapFormatError);
    await throws(() => createSourceMapConsumer({ version: 3, sources: [], mappings: 'AA' }), SourceMapFormatError);
    await throws(() => createSourceMapConsumer('{not-json'), SourceMapFormatError);
    await throws(() => createSourceMapConsumer({ version: 3, mappings: '' }), SourceMapFormatError);
  });

  // ---------- 合成样例结构 ----------
  const releasesDoc = await loadJson('releases.json');
  const releases = releasesDoc.releases;
  const byId = new Map(releases.map((r) => [r.releaseId, r]));

  await test('合成样例：三代脚本同名 bundle.js，但地图路径相互独立', () => {
    for (const id of RELEASE_IDS_THREE) {
      const r = byId.get(id);
      ok(r, `存在发布版本 ${id}`);
      eq(r.fileName, 'bundle.js', `${id} 同名脚本`);
      ok(r.mapPath.startsWith(`maps/${id}/`), `${id} 地图按版本分目录`);
    }
    eq(byId.get('v1').mapPath, 'maps/v1/bundle.js.map');
    eq(byId.get('v2').mapPath, 'maps/v2/bundle.js.map');
    eq(byId.get('v3').mapPath, 'maps/v3/bundle.js.map');
  });

  const scenarioA = await loadJson('diagnostics-alternating.json');
  const scenarioB = await loadJson('diagnostics-threeway.json');
  const scenarioC = await loadJson('diagnostics-edge.json');

  await test('场景 A：恰好 32 卡且 v1/v2 严格交替、id 唯一、成对共享生成坐标', () => {
    eq(scenarioA.cards.length, 32);
    const ids = new Set();
    scenarioA.cards.forEach((card, i) => {
      eq(card.releaseId, i % 2 === 0 ? 'v1' : 'v2', `第 ${i + 1} 卡轮流归属`);
      ok(!ids.has(card.id), `id 唯一 ${card.id}`);
      ids.add(card.id);
      deepEq(card.generated, HOTSPOTS[Math.floor(i / 2) % HOTSPOTS.length], '热点坐标');
      ok(card.expected && card.expected.source, '每张卡带合成真值 expected');
    });
    deepEq(scenarioA.cards[0].generated, scenarioA.cards[1].generated, '首对卡同一生成位置');
    ok(
      scenarioA.cards[0].expected.source !== scenarioA.cards[1].expected.source ||
        scenarioA.cards[0].expected.line !== scenarioA.cards[1].expected.line,
      '同一生成位置在两版地图中指向不同原始位置',
    );
  });

  await test('场景 B：32 卡按 v1/v2/v3 三版交错，三元组共享生成坐标', () => {
    eq(scenarioB.cards.length, 32);
    const counts = { v1: 0, v2: 0, v3: 0 };
    scenarioB.cards.forEach((card, i) => {
      eq(card.releaseId, RELEASE_IDS_THREE[i % 3], `第 ${i + 1} 卡三版循环`);
      counts[card.releaseId] += 1;
      deepEq(card.generated, HOTSPOTS[Math.floor(i / 3) % HOTSPOTS.length], '三元组热点');
    });
    deepEq(counts, { v1: 11, v2: 11, v3: 10 }, '三版卡数分布');
  });

  // 带调用计数与微小延迟的地图加载器，强制并发重叠以验证 in-flight 去重
  function countingLoader(callLog, delayMs = 8) {
    return async (release) => {
      callLog.push({ releaseId: release.releaseId, mapPath: release.mapPath });
      if (delayMs) await new Promise((r) => setTimeout(r, delayMs));
      return loadJson(release.mapPath);
    };
  }

  // ---------- 核心验收：正确管线 ----------
  await test('核心 A：32 张交替卡全部按各自版本恢复原始行列（对照合成真值）', async () => {
    const callLog = [];
    const cache = new LocationMapCache({ loadMap: countingLoader(callLog) });
    const results = await Promise.all(scenarioA.cards.map((c) => enrichCard(c, cache, releases)));

    for (const card of scenarioA.cards) {
      const r = results.find((x) => x.id === card.id);
      eq(r.status, 'resolved', `${card.id} 应命中地图（实际 ${r.status}: ${r.error ?? ''}）`);
      eq(r.match, true, `${card.id} 原始行列与 ${card.releaseId} 版本真值一致`);
      deepEq(
        { source: r.original.source, line: r.original.line, column: r.original.column, name: r.original.name },
        card.expected,
        `${card.id} 精确定位`,
      );
    }

    // 题面硬性锚点：第一对同位置卡分别回到 v1/v2 的不同原始行列
    eq(results[0].original.source, 'src/checkout.js');
    eq(results[0].original.line, 13);
    eq(results[0].original.column, 10);
    eq(results[0].original.name, 'checkout');
    eq(results[1].original.source, 'src/checkout.js');
    eq(results[1].original.line, 6);
    eq(results[1].original.column, 17);
    eq(results[1].original.name, 'checkout');

    // 每版完整定位资料最多读取一次（32 卡并发交错）
    const paths = callLog.map((c) => c.mapPath);
    eq(paths.length, 2, '加载器只被调用 2 次（每版一次）');
    eq(paths.filter((p) => p === 'maps/v1/bundle.js.map').length, 1, 'v1 地图完整读取 1 次');
    eq(paths.filter((p) => p === 'maps/v2/bundle.js.map').length, 1, 'v2 地图完整读取 1 次');
    const stats = cache.stats();
    eq(stats.totalSuccessfulReads, 2);
    eq(stats.perRelease.v1.successfulReads, 1);
    eq(stats.perRelease.v2.successfulReads, 1);
    ok(!stats.perRelease.v3, '未涉及的 v3 地图不被预读（数据最小化/懒加载）');
  });

  await test('回放引擎：onResolved 按抵达顺序回调，返回数组保持输入顺序', async () => {
    const callLog = [];
    const cache = new LocationMapCache({ loadMap: countingLoader(callLog, 0) });
    const callbackOrder = [];
    const ordered = await replayBatch(scenarioA.cards, {
      arrivalDelay: () => 0,
      resolve: (card) => enrichCard(card, cache, releases),
      onResolved: (enriched) => callbackOrder.push(enriched.id),
    });
    eq(ordered.length, 32);
    deepEq(ordered.map((r) => r.id), scenarioA.cards.map((c) => c.id), '结果顺序与输入一致');
    eq(callbackOrder.length, 32);
    eq(cache.stats().totalSuccessfulReads, 2, '回放后仍是每版一次');
  });

  await test('核心 B：切换到第三个版本后，32 张三版交错卡全部正确且每版只读一次', async () => {
    const callLog = [];
    const cache = new LocationMapCache({ loadMap: countingLoader(callLog) });
    const results = await Promise.all(scenarioB.cards.map((c) => enrichCard(c, cache, releases)));

    for (const card of scenarioB.cards) {
      const r = results.find((x) => x.id === card.id);
      eq(r.status, 'resolved', `${card.id} 命中（${r.error ?? r.status}）`);
      eq(r.match, true, `${card.id} 归属 ${card.releaseId} 的原始行列`);
    }

    // 三元组首组：同一生成 (12,3) → 三个版本三个不同原始位置
    eq(results[0].original.source, 'src/checkout.js');
    deepEq([results[0].original.line, results[0].original.column], [13, 10], 'v1 锚点');
    eq(results[1].original.source, 'src/checkout.js');
    deepEq([results[1].original.line, results[1].original.column], [6, 17], 'v2 锚点');
    eq(results[2].original.source, 'src/order/checkout.ts');
    deepEq([results[2].original.line, results[2].original.column], [12, 17], 'v3 锚点');

    const stats = cache.stats();
    eq(stats.totalSuccessfulReads, 3, '三版各完整读取一次');
    for (const id of RELEASE_IDS_THREE) eq(stats.perRelease[id].successfulReads, 1, `${id} 只读一次`);
    eq(callLog.length, 3);
  });

  // ---------- 对照：旧逻辑必然复现“串版 + 32 次重读” ----------
  await test('对照旧逻辑：固定当前版本 v1 解析 32 交替卡 → 16 张 v2 卡全部串版，且读取 32 次', async () => {
    const legacy = new LegacyCurrentVersionResolver({
      loadMap: (r) => loadJson(r.mapPath),
      releases,
      currentReleaseId: 'v1',
    });
    const results = [];
    for (const card of scenarioA.cards) results.push(await legacy.resolve(card));

    eq(legacy.reads, 32, '旧逻辑每张卡完整重读一次');
    const wrong = results.filter((r) => r.match === false);
    eq(wrong.length, 16, '恰好 16 张 v2 卡被挂到 v1 地图');
    ok(wrong.every((r) => r.releaseId === 'v2' && r.resolvedWithReleaseId === 'v1'), '错卡均为 v2 记录误用 v1 地图');
    eq(results.filter((r) => r.releaseId === 'v1' && r.match === true).length, 16, 'v1 卡恰好全部正确');
  });

  await test('对照旧逻辑：回放中途把当前版本从 v1 切到 v2，迟到记录仍被挂到当前版本', async () => {
    const legacy = new LegacyCurrentVersionResolver({
      loadMap: (r) => loadJson(r.mapPath),
      releases,
      currentReleaseId: 'v1',
    });
    const firstHalf = [];
    for (let i = 0; i < 16; i += 1) firstHalf.push(await legacy.resolve(scenarioA.cards[i]));
    legacy.setCurrentRelease('v2'); // 模拟灰度控制台中途切换
    const secondHalf = [];
    for (let i = 16; i < 32; i += 1) secondHalf.push(await legacy.resolve(scenarioA.cards[i]));
    const all = [...firstHalf, ...secondHalf];

    eq(legacy.reads, 32);
    eq(all.filter((r) => r.match === false).length, 16, '切换后两半各有 8 张串版');
    // 关键：正确管线在同样的“切换”扰动下仍 0 错（前面核心 A/B 已证明不读当前指针）
    const correctCache = new LocationMapCache({ loadMap: (r) => loadJson(r.mapPath) });
    const correct = await Promise.all(scenarioA.cards.map((c) => enrichCard(c, correctCache, releases)));
    eq(correct.filter((r) => r.match === false).length, 0, '正确管线不受当前版本切换影响');
  });

  await test('对照旧逻辑：三版交错下强制当前 v3 → 仅 10 张 v3 卡正确，22 张串版', async () => {
    const legacy = new LegacyCurrentVersionResolver({
      loadMap: (r) => loadJson(r.mapPath),
      releases,
      currentReleaseId: 'v3',
    });
    const results = [];
    for (const card of scenarioB.cards) results.push(await legacy.resolve(card));
    eq(legacy.reads, 32);
    eq(results.filter((r) => r.match === true).length, 10, '只有原生 v3 的 10 张正确');
    eq(results.filter((r) => r.match === false).length, 22);
  });

  // ---------- 边界与防御性降级 ----------
  await test('边界场景：未知版本/无映射/非法坐标/损坏地图/超范围均结构化降级不崩溃', async () => {
    const cache = new LocationMapCache({ loadMap: (r) => loadJson(r.mapPath) });
    const results = await Promise.all(scenarioC.cards.map((c) => enrichCard(c, cache, releases)));
    const byCard = new Map(results.map((r) => [r.id, r]));

    eq(byCard.get('ERR-C-0001').status, 'unknown_release');
    eq(byCard.get('ERR-C-0002').status, 'unmapped');
    eq(byCard.get('ERR-C-0003').status, 'invalid_position');
    eq(byCard.get('ERR-C-0004').status, 'map_load_failed');
    eq(byCard.get('ERR-C-0005').status, 'resolved');
    eq(byCard.get('ERR-C-0005').match, true);
    eq(byCard.get('ERR-C-0006').status, 'unmapped');

    const summary = summarize(results);
    eq(summary.total, 6);
    eq(summary.resolved, 1);
    eq(summary.unknownRelease, 1);
    eq(summary.unmapped, 2);
    eq(summary.invalidPosition, 1);
    eq(summary.mapLoadFailed, 1);

    const stats = cache.stats();
    eq(stats.perRelease['bad-map'].readAttempts, 1);
    eq(stats.perRelease['bad-map'].successfulReads ?? 0, 0, '损坏地图不计成功读取');
    eq(stats.perRelease.v1.successfulReads, 1); // C2 无映射但地图成功加载并缓存；C5 命中
  });

  await test('缓存韧性：加载失败不缓存，重试成功后只缓存一次', async () => {
    let attempts = 0;
    const goodMap = await loadJson('maps/v1/bundle.js.map');
    const cache = new LocationMapCache({
      loadMap: async () => {
        attempts += 1;
        if (attempts === 1) throw new Error('synthetic transient read failure');
        return goodMap;
      },
    });
    await throws(() => cache.get({ releaseId: 'flaky', mapPath: 'x' }), Error);
    const consumer = await cache.get({ releaseId: 'flaky', mapPath: 'x' });
    ok(consumer.segmentCount > 0);
    await cache.get({ releaseId: 'flaky', mapPath: 'x' });
    eq(attempts, 2, '失败重试一次，成功后命中缓存不再读取');
    eq(cache.stats().perRelease.flaky.successfulReads, 1);
  });

  await test('缓存键隔离：同名文件不同 releaseId 得到互不相同的消费者', async () => {
    const cache = new LocationMapCache({ loadMap: (r) => loadJson(r.mapPath) });
    const v1 = await cache.get(byId.get('v1'));
    const v2 = await cache.get(byId.get('v2'));
    const v3 = await cache.get(byId.get('v3'));
    ok(v1 !== v2 && v2 !== v3 && v1 !== v3);
    eq((await cache.get(byId.get('v1'))), v1, '同版本返回同一消费者实例');
    eq(v1.resolve(HOTSPOTS[0]).line, 13);
    eq(v2.resolve(HOTSPOTS[0]).line, 6);
    eq(v3.resolve(HOTSPOTS[0]).line, 12);
  });

  // ---------- 性能：大批量交错只走缓存命中 ----------
  await test('性能：3000 张两版交错卡解析快速完成且地图仍只读 2 次', async () => {
    const PERF_N = 3000;
    const perfCards = Array.from({ length: PERF_N }, (_, i) => {
      const releaseId = i % 2 === 0 ? 'v1' : 'v2';
      const h = HOTSPOTS[Math.floor(i / 2) % HOTSPOTS.length];
      return { id: `PERF-${i}`, releaseId, fileName: 'bundle.js', generated: { ...h } };
    });
    const cache = new LocationMapCache({ loadMap: (r) => loadJson(r.mapPath) });
    const started = Date.now();
    const results = await Promise.all(perfCards.map((c) => enrichCard(c, cache, releases)));
    const elapsed = Date.now() - started;
    eq(results.length, PERF_N);
    ok(results.every((r) => r.status === 'resolved'), '全部命中');
    eq(cache.stats().totalSuccessfulReads, 2);
    ok(elapsed < 2000, `3000 卡解析耗时 ${elapsed}ms 应 < 2000ms`);
  });
}
