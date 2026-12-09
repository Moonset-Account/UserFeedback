// 真实端到端测试：启动 127.0.0.1 静态服务器承载 web/，运行与浏览器同一套
// i18n-runtime / label-stream / verification 模块，验证功能、字节预算、
// 去重、顺序无关性、错误路径与性能。全部使用合成输入，不访问网络。
import { describe, test, before, after, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

import { startStaticServer } from './helpers/static-server.mjs';
import {
  I18nRuntime,
  coldWalkSpecs,
  evaluateBudget,
  naiveWaterfallPlan,
  sumSpecBytes,
  BUDGET_MAX_BYTES
} from '../web/i18n-runtime.mjs';
import { PACKAGE_SPECS, getPackageSpec } from '../web/i18n-package-manifest.mjs';
import { buildLabelStream, shuffleLabels, summarizeStream } from '../web/label-stream.mjs';
import { collectWalkChecks, ROUTING_TABLE } from '../web/verification.mjs';

const FR_SPECS = PACKAGE_SPECS.filter((s) => s.lang === 'fr-CA');

function countsByPath(requests) {
  const counts = new Map();
  for (const req of requests) counts.set(req.path, (counts.get(req.path) ?? 0) + 1);
  return counts;
}

// 按题面六条路由事实逐张核对解析结果；只校验本批 labels 覆盖到的（厅,key）组合。
function assertRouting(results, labels) {
  const byId = new Map(results.map((r) => [r.labelId, r]));
  const comboLabel = new Map(labels.map((label) => [`${label.hall}:${label.key}`, label]));
  for (const row of ROUTING_TABLE) {
    const label = comboLabel.get(`${row.hall}:${row.key}`);
    if (!label) continue;
    const result = byId.get(label.id);
    assert.ok(result, `展签 ${label.id} 应有解析结果`);
    assert.equal(result.missing, false);
    assert.equal(result.sourcePackageId, row.expectedPackageId,
      `${row.hall}.${row.key} 应来自 ${row.expectedPackageId}，实际 ${result.sourcePackageId}`);
    assert.equal(result.text, getPackageSpec(row.expectedPackageId).messages[row.key]);
  }
}

describe('展馆法语 i18n 冷走读（真实 localhost HTTP）', () => {
  let server;

  before(async () => {
    server = await startStaticServer();
  });

  after(async () => {
    await server.stop();
  });

  beforeEach(() => {
    server.requests.length = 0;
  });

  test('浏览器入口 index.html / app.js / 核心模块均可经 HTTP 200 打开', async () => {
    const indexRes = await fetch(`${server.url}index.html`);
    assert.equal(indexRes.status, 200);
    const html = await indexRes.text();
    assert.match(html, /双厅交错展签/);
    assert.match(html, /app\.js/);

    for (const path of ['app.js', 'i18n-runtime.mjs', 'i18n-package-manifest.mjs', 'label-stream.mjs', 'verification.mjs', 'styles.css']) {
      const res = await fetch(`${server.url}${path}`);
      assert.equal(res.status, 200, `${path} 应可访问`);
      assert.match(res.headers.get('content-type') ?? '', /(javascript|text\/css)/);
    }
  });

  test('四个语言包经 HTTP 的 Content-Length 与题面字节数逐字节相等', async () => {
    for (const spec of FR_SPECS) {
      const res = await fetch(`${server.url}${spec.file}`);
      assert.equal(res.status, 200);
      assert.equal(Number(res.headers.get('content-length')), spec.targetBytes,
        `${spec.file} Content-Length 应为 ${spec.targetBytes}`);
      const body = Buffer.from(await res.arrayBuffer());
      assert.equal(body.length, spec.targetBytes, `${spec.file} 响应正文应为 ${spec.targetBytes} 字节`);
    }
  });

  test('正常旅程：首屏第一厅（1664 B）→ 切换第二厅（再增 512 B）= 2176 B', async (t) => {
    const rt = new I18nRuntime({ baseUrl: server.url });
    const stream = buildLabelStream(24);
    const h1Labels = stream.filter((l) => l.hall === 'h1');
    const h2Labels = stream.filter((l) => l.hall === 'h2');
    assert.equal(h1Labels.length, 12);
    assert.equal(h2Labels.length, 12);

    // 阶段一：首屏只有第一厅的展签出现。
    const h1Results = await rt.resolveAll(h1Labels);
    assertRouting(h1Results, h1Labels);
    assert.equal(rt.totalBodyBytes, 384 + 768 + 512);
    assert.equal(rt.totalBodyBytes, 1664);
    let pathCounts = countsByPath(server.requests);
    assert.equal(pathCounts.get('/i18n/common.fr-CA.js'), 1);
    assert.equal(pathCounts.get('/i18n/supplement.fr-CA.js'), 1);
    assert.equal(pathCounts.get('/i18n/hall1.fr-CA.js'), 1);
    assert.equal(pathCounts.get('/i18n/hall2.fr-CA.js'), undefined);
    assert.equal(pathCounts.get('/i18n/de/de.main.js'), undefined);

    // 阶段二：切到第二展厅，交错流中第二厅展签开始读到新主包译文。
    const h2Results = await rt.resolveAll(h2Labels);
    assertRouting(h2Results, h2Labels);
    assertRouting([...h1Results, ...h2Results], stream);
    assert.equal(rt.totalBodyBytes, 2176);
    const budget = evaluateBudget(rt.totalBodyBytes);
    assert.equal(budget.ok, true);
    assert.equal(budget.remaining, 0);

    pathCounts = countsByPath(server.requests);
    for (const spec of FR_SPECS) {
      assert.equal(pathCounts.get(`/${spec.file}`), 1, `${spec.file} 全旅程只传输一次`);
    }
    assert.equal(pathCounts.get('/i18n/de/de.main.js'), undefined, '德语展从未打开，零请求');
    t.diagnostic(`冷走两厅实际传输语言脚本正文 ${rt.totalBodyBytes} B（上限 ${BUDGET_MAX_BYTES} B）`);
  });

  test('正常：24 张交错展签并发出现，每张都读到本厅译文，页面自检全部通过', async () => {
    const rt = new I18nRuntime({ baseUrl: server.url });
    const labels = buildLabelStream(24);
    const summary = summarizeStream(labels);
    assert.equal(summary.count, 24);
    assert.deepEqual(summary.halls.sort(), ['h1', 'h2']);
    assert.equal(summary.combos['h1:a'], 4);
    assert.equal(summary.combos['h2:a'], 4);
    assert.equal(summary.combos['h1:b'], 4);
    assert.equal(summary.combos['h2:b'], 4);
    assert.equal(summary.combos['h1:c'], 4);
    assert.equal(summary.combos['h2:c'], 4);

    const results = await rt.resolveAll(labels);
    assert.equal(results.length, 24);
    assertRouting(results, labels);

    const report = collectWalkChecks({ runtime: rt, labels, results });
    const failed = report.checks.filter((c) => !c.pass);
    assert.equal(failed.length, 0, `自检失败项：${failed.map((c) => c.name + '｜' + c.detail).join('；')}`);
    assert.equal(report.allPass, true);
  });

  for (const count of [20, 24, 30]) {
    test(`边界数量：${count} 张展签（题面 20–30 区间）全部正确且预算仍为 2176`, async () => {
      const rt = new I18nRuntime({ baseUrl: server.url });
      const labels = buildLabelStream(count);
      assert.ok(labels.length >= 20 && labels.length <= 30);
      const results = await rt.resolveAll(labels);
      assertRouting(results, labels);
      assert.equal(rt.totalBodyBytes, 2176);

      const report = collectWalkChecks({ runtime: rt, labels, results });
      assert.equal(report.allPass, true,
        report.checks.filter((c) => !c.pass).map((c) => c.name).join('; '));

      const pathCounts = countsByPath(server.requests);
      for (const spec of FR_SPECS) assert.equal(pathCounts.get(`/${spec.file}`), 1);
    });
  }

  test('并发去重：30 张展签同时解析，同一包的在途 Promise 合并、HTTP 每包仅一次', async () => {
    const rt = new I18nRuntime({ baseUrl: server.url });
    const spec = getPackageSpec('fr-CA.supplement');

    const p1 = rt.load(spec);
    const p2 = rt.load(spec);
    assert.equal(p1, p2, '同一包的并发 load 必须返回同一个在途 Promise');
    await Promise.all([p1, p2]);

    const labels = buildLabelStream(30);
    const results = await rt.resolveAll(labels);
    assertRouting(results, labels);

    const pathCounts = countsByPath(server.requests);
    for (const spec2 of FR_SPECS) {
      assert.equal(pathCounts.get(`/${spec2.file}`), 1, `${spec2.id} 只能有一次 HTTP 请求`);
    }
    assert.equal(rt.requestLog.length, 4);
    assert.equal(rt.totalBodyBytes, 2176);
  });

  test('切厅往返多次并重复渲染：缓存命中，字节与请求数不增长', async () => {
    const rt = new I18nRuntime({ baseUrl: server.url });
    const labels = buildLabelStream(30);
    await rt.resolveAll(labels);
    assert.equal(rt.totalBodyBytes, 2176);

    for (let round = 0; round < 3; round += 1) {
      await rt.ensureHall('h1');
      await rt.ensureHall('h2');
      const again = await rt.resolveAll(labels);
      assertRouting(again, labels);
    }
    assert.equal(rt.totalBodyBytes, 2176);
    const pathCounts = countsByPath(server.requests);
    for (const spec of FR_SPECS) assert.equal(pathCounts.get(`/${spec.file}`), 1);
  });

  test('顺序无关：多种打乱顺序（含逆序）下每张展签仍命中本厅正确译文', async () => {
    const base = buildLabelStream(24);
    const orders = [
      shuffleLabels(base, 1),
      shuffleLabels(base, 20261209),
      shuffleLabels(base, 987654321),
      [...base].reverse()
    ];
    for (const labels of orders) {
      const rt = new I18nRuntime({ baseUrl: server.url });
      const results = await rt.resolveAll(labels);
      assertRouting(results, labels);
      // 打乱后同一 (hall,key) 的所有展签结果必须完全一致（厅域隔离，不串文）。
      for (const row of ROUTING_TABLE) {
        const wanted = results.filter((r) => r.hall === row.hall && r.key === row.key);
        assert.ok(wanted.length > 0);
        const texts = new Set(wanted.map((r) => r.text));
        assert.equal(texts.size, 1, `${row.hall}.${row.key} 在交错顺序下译文必须唯一`);
        assert.equal(wanted[0].sourcePackageId, row.expectedPackageId);
      }
    }
  });

  test('预算边界：2176 判合格（相等），2177 判超支，计划求和精确', () => {
    assert.equal(evaluateBudget(2176).ok, true);
    assert.equal(evaluateBudget(2176).remaining, 0);
    assert.equal(evaluateBudget(2177).ok, false);
    assert.equal(evaluateBudget(2177).remaining, -1);
    assert.equal(evaluateBudget(0).ok, true);

    const plan = coldWalkSpecs(['h1', 'h2']);
    assert.deepEqual(plan.map((s) => s.id), [
      'fr-CA.common',
      'fr-CA.supplement',
      'fr-CA.hall1.main',
      'fr-CA.hall2.main'
    ]);
    assert.equal(sumSpecBytes(plan), 2176);
    assert.equal(plan.some((s) => s.id === 'de.main'), false);
  });

  test('旧瀑布建模：无去重切厅重拉为 3328 B，附带德语共 3928 B，均超 2176', () => {
    const frOld = naiveWaterfallPlan(['h1', 'h2'], { eagerExtraIds: [] });
    assert.equal(sumSpecBytes(frOld), 3328);
    assert.equal(frOld.filter((s) => s.id === 'fr-CA.common').length, 2);
    assert.equal(frOld.filter((s) => s.id === 'fr-CA.supplement').length, 2);

    const fullOld = naiveWaterfallPlan(['h1', 'h2']);
    assert.equal(sumSpecBytes(fullOld), 3928);
    assert.ok(sumSpecBytes(fullOld) > BUDGET_MAX_BYTES);
  });

  test('边界：未知 key 回退为 key 本身并标记 missing，不产生额外包请求', async () => {
    const rt = new I18nRuntime({ baseUrl: server.url });
    const hit = await rt.resolve({ id: 'X1', hall: 'h1', key: 'not-a-real-key' });
    assert.equal(hit.missing, true);
    assert.equal(hit.text, 'not-a-real-key');
    assert.equal(hit.sourcePackageId, null);
    assert.equal(rt.requestLog.length, 3); // common + supplement + hall1
  });

  test('边界：未知展厅回退到共享链，c 仍由通用包提供', async () => {
    const rt = new I18nRuntime({ baseUrl: server.url });
    const hit = await rt.resolve({ id: 'X2', hall: 'unknown-hall', key: 'c' });
    assert.equal(hit.missing, false);
    assert.equal(hit.sourcePackageId, 'fr-CA.common');
    assert.equal(hit.text, getPackageSpec('fr-CA.common').messages.c);
  });

  test('错误路径：包 404 时 reject 并记录失败台账，失败后在途缓存被清除', async () => {
    const rt = new I18nRuntime({ baseUrl: server.url });
    const badSpec = {
      id: 'fixture.missing',
      file: 'i18n/does-not-exist.js',
      targetBytes: 0,
      lang: 'fr-CA',
      layer: 'main',
      hall: 'h1'
    };
    await assert.rejects(() => rt.load(badSpec), /HTTP 404/);
    assert.equal(rt.pending.has('fixture.missing'), false);
    assert.equal(rt.requestLog.length, 1);
    assert.equal(rt.requestLog[0].ok, false);
    assert.match(rt.requestLog[0].error ?? '', /HTTP 404/);
    const counts = countsByPath(server.requests);
    assert.equal(counts.get('/i18n/does-not-exist.js'), 1);
  });

  test('性能：30 张展签冷解析（真实 localhost 取包）与 1500 次同步查表均在宽松阈值内', async (t) => {
    const rt = new I18nRuntime({ baseUrl: server.url });
    const labels = buildLabelStream(30);

    const coldStart = performance.now();
    const results = await rt.resolveAll(labels);
    const coldMs = performance.now() - coldStart;
    assert.equal(results.length, 30);
    assertRouting(results, labels);
    t.diagnostic(`30 张展签冷解析（含 4 个包 HTTP 装载与脚本求值）耗时 ${coldMs.toFixed(2)} ms`);
    assert.ok(coldMs < 2000, `冷解析耗时 ${coldMs}ms 超过 2000ms 阈值`);

    const lookupStart = performance.now();
    for (let round = 0; round < 50; round += 1) {
      for (const label of labels) rt.lookup(label);
    }
    const lookupMs = performance.now() - lookupStart;
    t.diagnostic(`1500 次厅域分层同步查表耗时 ${lookupMs.toFixed(2)} ms`);
    assert.ok(lookupMs < 100, `同步查表耗时 ${lookupMs}ms 超过 100ms 阈值`);
  });
});
