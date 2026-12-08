/**
 * 浏览器测试页入口（browser-tests.html 加载）。
 * 复用与 Node 相同的核心用例，再追加只有真实浏览器才能覆盖的端到端用例：
 *   - 通过 fetch 从 localhost 静态服务取回真实 64 字节块，核对客户端与服务端双侧计数；
 *   - MapView canvas 像素逐字节读回；
 *   - MapView DOM 结构与版本角标。
 * 完成后把报告写入 DOM 与 window.__TEST_REPORT__，供 tools/run-browser-tests.js（CDP）读取。
 */

import { createHarness } from '../core/harness.js';
import { registerCoreCases } from './core-cases.js';
import { getScenario } from '../core/scenarios.js';
import { HttpTileSource } from '../core/sources.js';
import { VersionedTileCache, CoordinateOnlyCache } from '../core/cache.js';
import { runScenario } from '../core/runner.js';
import { makeTileBytes, bytesEqual } from '../core/tiles.js';
import { MapView } from '../view/map-view.js';
import { ok, eq, sameBytes } from '../core/harness.js';

async function fetchServerStats() {
  const res = await fetch('/__server-stats', { cache: 'no-store' });
  if (!res.ok) throw new Error(`/__server-stats ${res.status}`);
  return res.json();
}

function renderReport(report) {
  const root = document.getElementById('test-report');
  if (!root) return;
  root.innerHTML = '';
  const banner = document.createElement('div');
  banner.className = `report-banner ${report.ok ? 'is-pass' : 'is-fail'}`;
  banner.textContent = `${report.ok ? '✅ 全部通过' : '❌ 存在失败'}：${report.passed}/${report.total} 通过，失败 ${report.failed}`;
  root.appendChild(banner);

  for (const r of report.results) {
    const row = document.createElement('div');
    row.className = `report-row ${r.ok ? 'is-pass' : 'is-fail'}`;
    const head = document.createElement('div');
    head.className = 'report-head';
    head.textContent = `${r.ok ? 'PASS' : 'FAIL'}  [${r.group}] ${r.name}  (${r.ms}ms)`;
    row.appendChild(head);
    if (!r.ok) {
      const pre = document.createElement('pre');
      pre.className = 'report-error';
      pre.textContent = r.error || '未知错误';
      row.appendChild(pre);
    }
    root.appendChild(row);
  }
}

async function main() {
  const h = createHarness();
  registerCoreCases(h);

  h.group('F. 真实浏览器 HTTP 端到端（localhost 静态服务）');

  h.test('F1 HttpTileSource 经 fetch 跑完 32 样本：客户端 2560，服务端 40 请求/2560 字节', async () => {
    const before = await fetchServerStats();
    const source = new HttpTileSource({ baseUrl: location.origin });
    const cache = new VersionedTileCache(source);
    const report = await runScenario(getScenario('tiles-32'), cache);

    eq(report.ok, true, '浏览器内场景核验通过');
    eq(report.allByteExact, true, '96 次显示逐字节正确');
    eq(report.fetchedBytes, 2560, '客户端图源字节计数 2560');
    eq(source.stats.fetchCalls, 40, '真实 fetch 调用 40 次');
    eq(source.stats.bytesServed, 2560, 'fetch 响应字节合计 2560');

    const after = await fetchServerStats();
    const dReq = after.tileRequests - before.tileRequests;
    const dBytes = after.tileBytes - before.tileBytes;
    eq(dReq, 40, `服务端实际收到块请求 ${dReq} 次，应为 40`);
    eq(dBytes, 2560, `服务端实际发送块字节 ${dBytes}，应为 2560`);
  });

  h.test('F2 45 块平移场景经真实 HTTP：3648 字节 / 57 请求', async () => {
    const before = await fetchServerStats();
    const source = new HttpTileSource({ baseUrl: location.origin });
    const cache = new VersionedTileCache(source);
    const report = await runScenario(getScenario('tiles-45-pan'), cache);
    eq(report.allByteExact, true, '45 场景逐字节正确');
    eq(report.fetchedBytes, 3648, '客户端计数 3648');
    eq(source.stats.fetchCalls, 57, '57 次 fetch');
    const after = await fetchServerStats();
    eq(after.tileRequests - before.tileRequests, 57, '服务端块请求增量 57');
    eq(after.tileBytes - before.tileBytes, 3648, '服务端块字节增量 3648');
  });

  h.test('F3 缺陷基线经真实 HTTP 复现 3072（48 次请求）', async () => {
    const before = await fetchServerStats();
    const source = new HttpTileSource({ baseUrl: location.origin });
    const cache = new CoordinateOnlyCache(source);
    const report = await runScenario(getScenario('tiles-32'), cache);
    eq(report.allByteExact, true, '画面内容正确');
    eq(report.fetchedBytes, 3072, '浏览器内复现 3072 字节');
    eq(source.stats.fetchCalls, 48, '真实 HTTP 请求 48 次');
    const after = await fetchServerStats();
    eq(after.tileRequests - before.tileRequests, 48, '服务端请求增量 48');
    eq(after.tileBytes - before.tileBytes, 3072, '服务端字节增量 3072');
  });

  h.group('G. MapView 画布逐字节显示与 DOM');

  let fixture;
  let view;
  h.test('G1 MapView 按网格创建块 DOM，showTile 后角标反映版本', () => {
    fixture = document.createElement('div');
    fixture.style.position = 'fixed';
    fixture.style.left = '-9999px';
    fixture.style.width = '900px';
    fixture.style.height = '600px';
    document.body.appendChild(fixture);
    view = new MapView(fixture);
    view.setGrid(8, 4);
    eq(view.getTileCount(), 32, '创建 32 个块视图');
    eq(fixture.querySelectorAll('.tile').length, 32, 'DOM 中 32 个 .tile');
    eq(fixture.querySelectorAll('canvas.tile-canvas').length, 32, '每块一个 canvas');

    const bytesV1 = makeTileBytes(3, 0, 1);
    view.showTile({ x: 3, y: 0 }, 1, bytesV1, { flash: false });
    const tileEl = fixture.querySelector('.tile[data-x="3"][data-y="0"]');
    ok(tileEl.classList.contains('is-v1'), 'v1 样式类');
    eq(tileEl.querySelector('.tile-version').textContent, 'v1', '版本角标 v1');
    eq(view.getLastBytes({ x: 3, y: 0 }), bytesV1, '视图保留渲染所用字节引用');

    view.showTile({ x: 3, y: 0 }, 2, makeTileBytes(3, 0, 2), { flash: false });
    ok(tileEl.classList.contains('is-v2'), '切换后 v2 样式类');
    eq(tileEl.querySelector('.tile-version').textContent, 'v2', '版本角标切换为 v2');
  });

  h.test('G2 从可见 canvas 像素读回的 64 字节与负载逐字节相同（显示即字节）', () => {
    const coord = { x: 4, y: 2 };
    const bytes = makeTileBytes(coord.x, coord.y, 2);
    view.showTile(coord, 2, bytes, { flash: false });
    const readback = view.readPayloadBytes(coord);
    sameBytes(readback, bytes, 'canvas 中心采样解码出的 64 字节');
    eq(bytesEqual(readback, bytes), true, '逐字节相等');
  });

  h.test('G3 平移/缩放变换改变 layer transform 且不影响像素内容', () => {
    const before = view.getTransform();
    view.zoomBy(2);
    const afterZoom = view.getTransform();
    ok(afterZoom.scale > before.scale, '放大后 scale 增大');
    view.panBy(40, -20);
    const afterPan = view.getTransform();
    eq(afterPan.tx, afterZoom.tx + 40, '横向平移 40px');
    eq(afterPan.ty, afterZoom.ty - 20, '纵向平移 -20px');
    const readback = view.readPayloadBytes({ x: 4, y: 2 });
    sameBytes(readback, makeTileBytes(4, 2, 2), '变换后像素内容仍逐字节正确');
    view.destroy();
    eq(fixture.querySelectorAll('.tile').length, 0, 'destroy 清理 DOM');
    fixture.remove();
  });

  const report = await h.run();
  renderReport(report);
  window.__TEST_REPORT__ = report;
  document.body.dataset.testDone = report.ok ? '1' : '0';
  document.title = `TEST_DONE ${report.passed}/${report.total} ${report.ok ? 'PASS' : 'FAIL'}`;

  if (!report.ok) {
    // 让控制台也留下失败信息，便于 headless 日志排查。
    for (const r of report.results.filter((x) => !x.ok)) {
      console.error(`[FAIL] ${r.group} > ${r.name}\n${r.error}`);
    }
  }
}

main().catch((err) => {
  const report = { total: 1, passed: 0, failed: 1, ok: false, results: [{ name: '浏览器套件启动异常', ok: false, error: String(err && err.stack || err) }] };
  window.__TEST_REPORT__ = report;
  document.body.dataset.testDone = '0';
  const pre = document.createElement('pre');
  pre.id = 'test-report';
  pre.textContent = String(err && err.stack || err);
  document.body.appendChild(pre);
  console.error(err);
});
