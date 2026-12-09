import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  ReadLedger,
  SourceStore,
  SourceBudgetExceededError,
  evaluateLedgerConstraints,
  collectInternalDetails,
} from '../src/core/source-store.js';
import { runTicket, STANDARD_TICKETS } from '../src/core/diagnostics.js';
import { loadShippedSourceMap, fsSourceLoader } from './helpers.mjs';

function makeStore(loader = fsSourceLoader()) {
  const ledger = new ReadLedger();
  return { store: new SourceStore({ load: loader, ledger }), ledger };
}

test('T1 仅包装段工单：所有卡片显示无原稿，且零原稿字节读取', async () => {
  const sm = await loadShippedSourceMap();
  // 加载器一旦被调用就失败 —— 证明无原稿路径完全不碰原稿正文。
  const { store, ledger } = makeStore(async () => {
    throw new Error('包装段工单不应加载任何原稿正文');
  });

  const result = await runTicket(STANDARD_TICKETS.WRAPPER_ONLY, {
    sourceMap: sm,
    store,
    includeInternalDetails: true,
    budgetBytes: 0,
    minimizationConstraints: STANDARD_TICKETS.WRAPPER_ONLY.minimizationConstraints,
  });

  assert.equal(result.budgetError, null);
  assert.equal(result.ledger.totalBytes, 0);
  assert.deepEqual(result.ledger.sourcesRead, []);
  assert.equal(ledger.totalBytes, 0);
  assert.equal(store.cache.size, 0);
  assert.equal(result.minimization.ok, true, JSON.stringify(result.minimization.checks));

  assert.equal(result.results.length, 3);
  for (const item of result.results) {
    assert.equal(item.card.cardKind, 'no-original', `帧 ${item.frame.id} 必须是无原稿卡`);
    assert.equal(item.card.title, '无原稿');
    assert.equal(item.card.sourceRead, false);
    assert.equal(item.resolution.status, 'no-original');
  }

  // 旧逻辑对照：373 守卫帧借到乙 L4；404 运行器帧同样借乙 L4；
  // 0 列位于所有业务段之前，旧逻辑也无段可借（applicable=false）。
  const guard = result.results.find((r) => r.frame.id === 'w-guard');
  assert.equal(guard.comparison.applicable, true);
  assert.equal(guard.comparison.wrongLocation, 'yi.js:4');
  const runner = result.results.find((r) => r.frame.id === 'w-runner');
  assert.equal(runner.comparison.applicable, true);
  assert.equal(runner.comparison.wrongLocation, 'yi.js:4');
  const prefix = result.results.find((r) => r.frame.id === 'w-prefix');
  assert.equal(prefix.comparison.applicable, false);
});

test('T2 夹着包装但只涉及甲：内部详情只读 jia.js 且总计 128 字节', async () => {
  const sm = await loadShippedSourceMap();
  const { store, ledger } = makeStore();

  const result = await runTicket(STANDARD_TICKETS.JIA_BRACKETED_BY_WRAPPER, {
    sourceMap: sm,
    store,
    includeInternalDetails: true,
    budgetBytes: 128,
    minimizationConstraints: STANDARD_TICKETS.JIA_BRACKETED_BY_WRAPPER.minimizationConstraints,
  });

  assert.equal(result.budgetError, null, JSON.stringify(result.budgetError));
  assert.equal(result.ledger.totalBytes, 128, '甲单元恰好 128 字节');
  assert.equal(ledger.bytesFor('jia.js'), 128);
  assert.equal(ledger.bytesFor('yi.js'), 0);
  assert.equal(ledger.wasRead('yi.js'), false);
  assert.deepEqual(result.ledger.sourcesRead, ['jia.js']);
  assert.equal(result.minimization.ok, true, JSON.stringify(result.minimization.checks));

  const byId = Object.fromEntries(result.results.map((r) => [r.frame.id, r]));
  assert.equal(byId['jia-l3'].card.cardKind, 'original');
  assert.equal(byId['jia-l3'].card.originalLocation.text, 'jia.js:3');
  assert.match(byId['jia-l3'].card.snippet.text, /JIA_NEG/);
  assert.equal(byId['jia-l4'].card.originalLocation.text, 'jia.js:4');
  assert.match(byId['jia-l4'].card.snippet.text, /JIA_ZERO/);
  assert.equal(byId['wrap-between-1'].card.cardKind, 'no-original');
  assert.equal(byId['wrap-between-2'].card.cardKind, 'no-original');

  // 包装帧卡片没有摘录、没有读取标记
  assert.equal(byId['wrap-between-1'].card.snippet, null);
  assert.equal(byId['wrap-between-1'].card.sourceRead, false);

  // 缓存：再次读取同一单元不重复记账
  const again = await store.readUnit('jia.js');
  assert.equal(again.bytes, 128);
  assert.equal(ledger.totalBytes, 128);
  assert.equal(ledger.readCallsFor('jia.js'), 1);
});

test('防御性预算：批次若实际涉及乙，128B 预算会被拒绝并留账', async () => {
  const sm = await loadShippedSourceMap();
  const { store, ledger } = makeStore();
  const mixedTicket = {
    id: 'T3-both',
    frames: [
      { id: 'jia', generatedLine: 1, generatedColumn: 170 },
      { id: 'wrap', generatedLine: 1, generatedColumn: 193 },
      { id: 'yi', generatedLine: 1, generatedColumn: 220 },
    ],
  };
  const result = await runTicket(mixedTicket, {
    sourceMap: sm,
    store,
    includeInternalDetails: true,
    budgetBytes: 128,
  });
  assert.ok(result.budgetError, '应抛出预算超限并被流水线捕获');
  assert.equal(result.budgetError.usedBytes, 256);
  assert.equal(result.budgetError.budgetBytes, 128);
  assert.equal(ledger.totalBytes, 256); // 两次单元读取都已记账
  assert.ok(ledger.wasRead('jia.js') && ledger.wasRead('yi.js'));
  assert.throws(() => {
    throw new SourceBudgetExceededError('x', { usedBytes: 1, budgetBytes: 0 });
  }, /x/);
});

test('不开启内部详情时，工单流水线完全不接触 SourceStore 读取', async () => {
  const sm = await loadShippedSourceMap();
  const { store, ledger } = makeStore(async () => {
    throw new Error('不应读取');
  });
  const result = await runTicket(STANDARD_TICKETS.JIA_BRACKETED_BY_WRAPPER, {
    sourceMap: sm,
    store,
    includeInternalDetails: false,
  });
  assert.ok(result.ledger, '仍返回台账摘要');
  assert.equal(result.ledger.totalBytes, 0);
  assert.deepEqual(result.ledger.sourcesRead, []);
  assert.equal(ledger.totalBytes, 0);
  for (const item of result.results) assert.equal(item.card.snippet, null);
});

test('ReadLedger 与约束评估的边界行为', () => {
  const ledger = new ReadLedger();
  ledger.record('jia.js', 128);
  const ok = evaluateLedgerConstraints(ledger, {
    maxTotalBytes: 128,
    mustRead: ['jia.js'],
    mustNotRead: ['yi.js'],
    expectSources: ['jia.js'],
  });
  assert.equal(ok.ok, true);
  assert.equal(ok.checks.length, 4);

  const bad = evaluateLedgerConstraints(ledger, { maxTotalBytes: 127 });
  assert.equal(bad.ok, false);
  assert.match(bad.checks.find((c) => c.id === 'max-total-bytes').detail, /128B \/ 上限 127B/);

  assert.throws(() => ledger.record('x.js', -1), /非负整数/);
});

test('collectInternalDetails 只读取被原始帧引用的来源', async () => {
  const sm = await loadShippedSourceMap();
  const { store, ledger } = makeStore();
  const resolutions = [
    { status: 'no-original', source: null, sourceLine: null },
    { status: 'original', source: 'jia.js', sourceLine: 3 },
    { status: 'no-original', source: null, sourceLine: null },
  ];
  const details = await collectInternalDetails(resolutions, { store });
  assert.deepEqual(Object.keys(details), ['jia.js']);
  assert.equal(ledger.totalBytes, 128);
  assert.ok(details['jia.js'].lines.has(3));
});
