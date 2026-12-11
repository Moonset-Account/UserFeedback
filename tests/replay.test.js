/**
 * replay.test.js —— 回放引擎与数据最小化计量测试（node --test，零依赖、纯内存）。
 * 运行：npm test
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { parseSymbolText, createMaterialStore, runReplay, routingProjection } from '../src/replay.js';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, '..');
const alerts = JSON.parse(readFileSync(join(ROOT, 'data', 'alerts.json'), 'utf8'));

/** 构造内存假资料加载器：记录调用、按方案延迟、返回 4096 字节与少量符号。 */
function fakeLoader(calls, delays = { old: 0, new: 0 }, symbolIds = new Set()) {
  return (key) => {
    calls.push(key);
    return new Promise((resolve) => {
      setTimeout(() => {
        const symbols = new Map();
        for (const id of symbolIds) {
          symbols.set(id, { id, label: `合成符号 ${id}`, detail: 'test' });
        }
        resolve({ key, url: `memory:${key}.sym`, bytes: 4096, symbols });
      }, delays[key] ?? 0);
    });
  };
}

test('parseSymbolText 只解析记录行，忽略头注释与 # 填充', () => {
  const text = [
    '# header line',
    'SYM-OLD-0001|折页锚点|列12旧版折页段',
    'SYM-NEW-0007|印章印纹',
    '####padding####',
    'not-a-record',
    '',
  ].join('\n');
  const map = parseSymbolText(text);
  assert.equal(map.size, 2);
  assert.equal(map.get('SYM-OLD-0001').label, '折页锚点');
  assert.equal(map.get('SYM-OLD-0001').detail, '列12旧版折页段');
  assert.equal(map.get('SYM-NEW-0007').label, '印章印纹');
});

test('37 条交错回放：每版资料只加载一次，总正文恰好 8192 B（<= 8 KiB）', async () => {
  const calls = [];
  const symbolIds = new Set(alerts.map((a) => a.symbol).filter(Boolean));
  const store = createMaterialStore(fakeLoader(calls, { old: 0, new: 0 }, symbolIds));
  const { rows, metrics } = await runReplay(alerts, { store });

  assert.equal(rows.length, 37);
  assert.equal(calls.length, 2, 'loader 只应被调用两次（每版本一次）');
  assert.deepEqual([...calls].sort(), ['new', 'old']);
  assert.equal(metrics.loaderCalls, 2);
  assert.equal(metrics.fetchCountByKey.old, 1);
  assert.equal(metrics.fetchCountByKey.new, 1);
  assert.equal(metrics.bytesByKey.old, 4096);
  assert.equal(metrics.bytesByKey.new, 4096);
  assert.equal(metrics.totalBytes, 8192);
  assert.ok(metrics.totalBytes <= 8192, '总正文不得超过 8 KiB');
  assert.equal(rows.every((r) => r.status === 'ok'), true);
  assert.equal(rows.every((r) => r.materialState === 'ready'), true);
  // 夹具里的符号 ID 都在假资料表中
  const enriched = rows.filter((r) => r.symbolInfo);
  assert.equal(enriched.length, 37);
  assert.ok(enriched.every((r) => r.symbolInfo.found), '所有夹具符号都应能富化');
});

test('并发与重复 get 复用同一 Promise，不会重复加载', async () => {
  let calls = 0;
  const store = createMaterialStore((key) => {
    calls += 1;
    return Promise.resolve({ key, bytes: 4096, symbols: new Map() });
  });
  const [a, b] = await Promise.all([store.get('old'), store.get('old'), store.get('new')]);
  assert.equal(a.bytes, 4096);
  assert.equal(b.bytes, 4096);
  assert.equal(calls, 2);
  await store.settle();
});

test('资料到达顺序不固定：旧晚到 / 新晚到两种调度下路由投影完全一致', async () => {
  async function runWith(delays) {
    const store = createMaterialStore(fakeLoader([], delays, new Set()));
    const { rows, metrics } = await runReplay(alerts, { store });
    return { projection: routingProjection(rows), arrivals: metrics.arrivals.map((a) => a.key) };
  }
  // 主场景：旧资料延迟返回（样例描述）
  const lateOld = await runWith({ old: 120, new: 10 });
  // 反序调度：新版延迟
  const lateNew = await runWith({ old: 10, new: 120 });

  assert.deepEqual(lateOld.arrivals, ['new', 'old']);
  assert.deepEqual(lateNew.arrivals, ['old', 'new']);
  assert.deepEqual(lateOld.projection, lateNew.projection);
  // 与直接纯路由（无资料）结果也一致
  const { routeAlert } = await import('../src/core.js');
  const pure = alerts.map((a) => {
    const r = routeAlert(a);
    return {
      alertId: r.id, status: r.status, releaseKey: r.releaseKey ?? null,
      column: r.column ?? null, segmentId: r.segmentId ?? null, verdict: r.verdict ?? null, reason: r.reason ?? null,
    };
  });
  assert.deepEqual(lateOld.projection, pure);
});

test('坏告警不触发资料加载且被标记 invalid；好告警仍正常回放', async () => {
  const mixed = [
    { id: 'BAD1', release: 'PUB-UNKNOWN', package: 'main', column: 12 },
    ...alerts.slice(0, 5),
    { id: 'BAD2', release: 'old', package: 'wrong-pkg', column: 12 },
    { id: 'BAD3', release: 'new', package: 'main', position: 'not-a-column' },
  ];
  const calls = [];
  const store = createMaterialStore(fakeLoader(calls, { old: 0, new: 0 }, new Set()));
  const { rows, metrics } = await runReplay(mixed, { store });
  assert.equal(rows.length, 8);
  const bad = rows.filter((r) => r.status === 'invalid');
  assert.equal(bad.length, 3);
  assert.deepEqual(bad.map((r) => r.stage).sort(), ['package', 'position', 'release']);
  assert.equal(bad.every((r) => r.materialState === 'not-needed'), true);
  assert.deepEqual([...calls].sort(), ['new', 'old']); // 5 条好告警涉及两版
  assert.equal(metrics.totalBytes, 8192);
});

test('runReplay 缺少 store 时抛出明确错误', async () => {
  await assert.rejects(() => runReplay([], {}), /requires a material store/);
});
