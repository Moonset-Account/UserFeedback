// 公开预览页主入口（浏览器 ES module）。
// 职责：冷开运行 A→换版 B 的真实 Worker 场景；展示缩略图；收集严格三字段报告；
// 运行数据最小化自检。本文件与 web/ 目录内任何代码都不引用 /internal 私有资料。

import { createRequestAudit } from './request-audit.mjs';
import { createPreviewScenario } from './scenario-engine.mjs';
import { auditOutboundPayloads } from '../shared/report-schema.mjs';

// 公开端自有构建配置（只含公开运行所需信息；不含私有映射路径/稿号）。
const PUBLIC_BUILDS = [
  {
    id: 'A',
    label: '构建 A（旧版）',
    fp: 'fp-A-7c4a91e0a2',
    workerUrl: '/web/workers/thumb-a.bundle.js',
    mainUrl: '/web/mains/main-a.bundle.js',
    workerEntry: 'thumb-worker/renderThumbnail',
    mainEntry: 'main/renderThumbnail',
    mainFileBase: 'main-a.bundle.js',
    headlineLine: 42,
    switchAtMs: 1100,
    mainFaultAtMs: 600,
    workerJobs: [
      { jobId: 'A-tile-01', seed: 11, width: 128, height: 96, target: 28, delayMs: 0 },
      { jobId: 'A-tile-02', seed: 23, width: 128, height: 96, target: 28, delayMs: 0 },
      { jobId: 'A-tile-03', seed: 37, width: 160, height: 120, target: 32, delayMs: 120 },
      { jobId: 'A-tile-04', seed: 51, width: 96, height: 96, target: 24, delayMs: 240 },
      { jobId: 'A-late-fault', seed: 99, width: 160, height: 120, target: 32, injectFault: 'renderThumbnail', delayMs: 3200 },
    ],
  },
  {
    id: 'B',
    label: '构建 B（新版）',
    fp: 'fp-B-2b8d55f7c1',
    workerUrl: '/web/workers/thumb-b.bundle.js',
    mainUrl: '/web/mains/main-b.bundle.js',
    workerEntry: 'thumb-worker/renderThumbnail',
    mainEntry: 'main/renderThumbnail',
    mainFileBase: 'main-b.bundle.js',
    headlineLine: 42,
    switchAtMs: 0,
    mainFaultAtMs: 500,
    workerJobs: [
      { jobId: 'B-tile-01', seed: 101, width: 128, height: 96, target: 28, delayMs: 0 },
      { jobId: 'B-tile-02', seed: 113, width: 128, height: 96, target: 28, delayMs: 0 },
      { jobId: 'B-tile-03', seed: 127, width: 160, height: 120, target: 32, delayMs: 120 },
      { jobId: 'B-tile-04', seed: 141, width: 96, height: 96, target: 24, delayMs: 240 },
      { jobId: 'B-fault', seed: 199, width: 160, height: 120, target: 32, injectFault: 'renderThumbnail', delayMs: 900 },
    ],
  },
];

// 与合成源稿中私有标记对应的前缀（仅用于本页泄漏自检；完整标记只存在于内部源稿夹具）。
const FORBIDDEN_PREFIXES = ['CANARY_JIA_', 'CANARY_YI_'];
const HEADLINE_KEY = (r) => `${r.fp}\u0000${r.entry}\u0000${r.line}`;
const EXPECTED_HEADLINES = [
  { fp: PUBLIC_BUILDS[0].fp, entry: 'thumb-worker/renderThumbnail', line: 42 },
  { fp: PUBLIC_BUILDS[1].fp, entry: 'thumb-worker/renderThumbnail', line: 42 },
  { fp: PUBLIC_BUILDS[0].fp, entry: 'main/renderThumbnail', line: 42 },
  { fp: PUBLIC_BUILDS[1].fp, entry: 'main/renderThumbnail', line: 42 },
].map(HEADLINE_KEY);

const audit = createRequestAudit();
audit.install(globalThis);

const outbox = []; // 实际外发的严格三字段报告（即使收集器不可达也保留）
let transportState = 'pending';

async function sendReport(report) {
  outbox.push(report);
  try {
    const res = await fetch('/api/reports', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(report),
    });
    transportState = res.ok ? 'sent' : `http-${res.status}`;
  } catch (err) {
    transportState = 'unreachable-static-mode';
  }
  renderTransport();
}

function loadMainAction(build) {
  return new Promise((resolve, reject) => {
    const existing = document.querySelector(`script[data-main-build="${build.id}"]`);
    if (existing && window.__thumbMain__) {
      resolve(window.__thumbMain__);
      return;
    }
    const script = document.createElement('script');
    script.src = build.mainUrl;
    script.async = false;
    script.dataset.mainBuild = build.id;
    script.addEventListener('load', () => {
      if (window.__thumbMain__) resolve(window.__thumbMain__);
      else reject(new Error('main bundle loaded but __thumbMain__ missing'));
    });
    script.addEventListener('error', () => reject(new Error(`main bundle failed: ${build.mainUrl}`)));
    document.head.appendChild(script);
  });
}

function createRealWorker(url) {
  const worker = new Worker(url); // 经审计包装器记录 URL
  worker.addEventListener('message', (event) => {
    const d = event.data;
    if (d && d.type === 'thumb') drawTile(d);
  });
  return worker;
}

const tilesEl = document.getElementById('tiles');
const tileCards = new Map();

function drawTile(d) {
  let card = tileCards.get(d.jobId);
  if (!card) {
    card = document.createElement('figure');
    card.className = 'tile-card';
    const canvas = document.createElement('canvas');
    canvas.width = d.width;
    canvas.height = d.height;
    const caption = document.createElement('figcaption');
    card.appendChild(canvas);
    card.appendChild(caption);
    tilesEl.appendChild(card);
    tileCards.set(d.jobId, card);
  }
  const canvas = card.querySelector('canvas');
  const ctx = canvas.getContext('2d');
  try {
    const pixels = new Uint8ClampedArray(d.pixels);
    ctx.putImageData(new ImageData(pixels, d.width, d.height), 0, 0);
    card.classList.add('painted');
    card.querySelector('figcaption').textContent = `${d.jobId} · ${d.width}×${d.height} · ${d.bytes}B`;
  } catch (err) {
    card.querySelector('figcaption').textContent = `${d.jobId} · 绘制失败 ${err.message}`;
  }
}

const reportTbody = document.querySelector('#reportTable tbody');
const phaseLabel = document.getElementById('phaseLabel');
const buildName = document.getElementById('buildName');
const buildFp = document.getElementById('buildFp');

function renderReportRow(event, index) {
  const r = event.report;
  const tr = document.createElement('tr');
  const channel = event.channel === 'worker' ? 'Worker 线程' : '主线程动作';
  const time = new Date(event.t).toLocaleTimeString('zh-CN', { hour12: false }) + `.${String(new Date(event.t).getMilliseconds()).padStart(3, '0')}`;
  tr.innerHTML = `<td>${index}</td><td>${time}</td><td><code>${r.fp}</code></td><td><code>${r.entry}</code></td><td class="line-cell">${r.line}</td><td>${channel} · ${event.buildId}</td>`;
  if (r.line !== 42) tr.classList.add('line-other');
  reportTbody.appendChild(tr);
}

function renderTransport() {
  const el = document.getElementById('transportState');
  const map = {
    pending: '报告通道：初始化…',
    sent: `报告通道：已 POST /api/reports（${outbox.length} 条，本地收集器落盘）`,
    'unreachable-static-mode': `报告通道：静态服务器无收集端点，${outbox.length} 条报告保留在本页 outbox（自检仍可核验载荷）`,
  };
  el.textContent = map[transportState] ?? `报告通道：${transportState}（${outbox.length} 条）`;
}

const scenario = createPreviewScenario({
  builds: PUBLIC_BUILDS,
  createWorker: createRealWorker,
  loadMainAction,
  sendReport,
  emit: (event) => {
    if (event.type === 'report') {
      renderReportRow(event, scenario.state.reports.length);
    }
    if (event.type === 'build-start') {
      buildName.textContent = event.buildId === 'A' ? 'A（旧版）' : 'B（新版）';
      buildFp.textContent = event.fp;
      phaseLabel.textContent = event.buildId === 'A' ? '冷开启动构建 A 缩略图线程…' : '已换版到构建 B；A 旧线程仍在处理延迟任务…';
    }
    if (event.type === 'switch') phaseLabel.textContent = '换版 A → B 完成；等待两版第 42 行真实报错…';
  },
});
window.__PUBLIC_APP__ = { audit, outbox, scenario, PUBLIC_BUILDS };

document.getElementById('rerunBtn').addEventListener('click', () => window.location.reload());
document.getElementById('switchBtn').addEventListener('click', () => { void scenario.switchTo('B'); });

function runSelfCheck() {
  const resources = audit.snapshotResourceTiming();
  const privateFromWrap = audit.privateHits.map((h) => ({ url: h.url, kind: h.kind }));
  const privateFromTiming = resources.filter((r) => r.private).map((r) => ({ url: r.url, kind: r.kind }));
  const privateHits = [...privateFromWrap, ...privateFromTiming];

  const keysInOrder = scenario.state.reports.map(HEADLINE_KEY);
  const keySet = new Set(keysInOrder);
  const missing = EXPECTED_HEADLINES.filter((k) => !keySet.has(k));

  const firstIndex = (predicate) => scenario.state.reports.findIndex(predicate);
  const firstBWorker42 = firstIndex((r) => r.fp === PUBLIC_BUILDS[1].fp && r.entry === 'thumb-worker/renderThumbnail' && r.line === 42);
  const firstAWorker42 = firstIndex((r) => r.fp === PUBLIC_BUILDS[0].fp && r.entry === 'thumb-worker/renderThumbnail' && r.line === 42);
  const lateOrderOk = firstBWorker42 >= 0 && firstAWorker42 >= 0 && firstBWorker42 < firstAWorker42;

  const payloadAudit = auditOutboundPayloads(outbox, FORBIDDEN_PREFIXES);
  const paintedTiles = document.querySelectorAll('.tile-card.painted canvas').length;
  const workerLineEvents = scenario.state.reportMeta.filter((m) => m.channel === 'worker');
  const allWorkerLine42 = workerLineEvents.length >= 2 && workerLineEvents.every((m) => m.eventLineno === 42 || m.stackLine === 42);

  const checks = [
    { id: 'no-private-requests', label: '公开端私有源资料响应数 = 0（fetch/XHR/Worker/ResourceTiming 四层观测）', pass: privateHits.length === 0, detail: privateHits },
    { id: 'four-headline-reports', label: '两版 Worker + 两版主线程同名动作均在真实生成行 42 报错（共 4 条 headline）', pass: missing.length === 0, detail: { missing, reportCount: scenario.state.reports.length } },
    { id: 'late-a-order', label: '到达顺序：B worker#42 先于 A 旧线程 worker#42（旧错晚到且指纹各自正确）', pass: lateOrderOk, detail: { firstBWorker42, firstAWorker42 } },
    { id: 'worker-lineno-real', label: 'Worker 报告行号来自 ErrorEvent.lineno，均为 42', pass: allWorkerLine42, detail: workerLineEvents.map((m) => ({ buildId: m.buildId, lineno: m.eventLineno, source: m.lineSource })) },
    { id: 'payload-minimal', label: '外发报告仅三字段且无合成源稿标记/正文泄漏', pass: payloadAudit.ok, detail: payloadAudit.violations },
    { id: 'tiles-painted', label: '普通预览真实渲染出 ≥8 张合成缩略图画布（正常条件）', pass: paintedTiles >= 8, detail: { paintedTiles } },
  ];
  const ok = checks.every((c) => c.pass);
  const result = { ok, finishedAt: new Date().toISOString(), checks, requestCount: audit.requests.length, requests: audit.requests.map((r) => ({ kind: r.kind, url: r.url })), reports: scenario.state.reports, tileCount: scenario.state.tileResults.length };
  window.__PUBLIC_SELFTEST__ = result;
  renderSelfCheck(result);
  return result;
}

function renderSelfCheck(result) {
  const list = document.getElementById('selfCheckList');
  list.innerHTML = '';
  for (const c of result.checks) {
    const li = document.createElement('li');
    li.className = c.pass ? 'check-pass' : 'check-fail';
    li.textContent = `${c.pass ? '✅' : '❌'} ${c.label}`;
    if (!c.pass && c.detail) {
      const pre = document.createElement('pre');
      pre.className = 'check-detail';
      pre.textContent = JSON.stringify(c.detail, null, 2);
      li.appendChild(pre);
    }
    list.appendChild(li);
  }
  const pre = document.getElementById('selfCheckJson');
  pre.textContent = JSON.stringify(result, null, 2);
  document.getElementById('selfCheckPanel').classList.add(result.ok ? 'panel-ok' : 'panel-fail');
}

// 冷开自动运行；?manual=1 时只装配，等待用户点“冷开重跑”。
const params = new URLSearchParams(location.search);
if (params.get('manual') !== '1') {
  renderTransport();
  const controller = scenario.run();
  controller.whenHeadline(9000).then(async () => {
    await new Promise((resolve) => setTimeout(resolve, 600)); // 等最后一批 resource timing / 绘制
    runSelfCheck();
  });
} else {
  renderTransport();
  document.getElementById('selfCheckList').innerHTML = '<li class="pending">manual 模式：点击“冷开重跑”开始。</li>';
}
