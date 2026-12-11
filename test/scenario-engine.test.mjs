import test from 'node:test';
import assert from 'node:assert/strict';
import { createPreviewScenario } from '../web/scenario-engine.mjs';

const FP_A = 'fp-A-7c4a91e0a2';
const FP_B = 'fp-B-2b8d55f7c1';

// 最小 Worker 替身：实现 addEventListener/postMessage，按作业延迟投递 error/message。
class FakeWorker {
  constructor(url) {
    this.url = url;
    this.listeners = { error: [], message: [] };
  }
  addEventListener(type, fn) {
    (this.listeners[type] ??= []).push(fn);
  }
  postMessage(msg) {
    const jobs = msg.jobs ?? [];
    const emitMessage = (data, delay = 0) => globalThis.setTimeout(() => {
      this.listeners.message.forEach((fn) => fn({ data }));
    }, delay);
    emitMessage({ type: 'ready' });
    for (const job of jobs) {
      if (job.injectFault === 'renderThumbnail') {
        globalThis.setTimeout(() => {
          this.listeners.error.forEach((fn) => fn({
            lineno: 42,
            filename: this.url,
            message: 'THUMB_FAULT @generated-line-42',
          }));
        }, job.delayMs ?? 0);
      } else {
        emitMessage({ type: 'thumb', jobId: job.jobId, width: job.target, height: Math.round(job.height * job.target / job.width), bytes: job.target * 4 }, job.delayMs ?? 0);
      }
    }
  }
  terminate() {}
}

function fakeMainAction(fileBase) {
  return {
    fp: undefined, // 由引擎用 build.fp 构造报告；action 仅负责抛栈
    entry: 'main/renderThumbnail',
    runRenderFault() {
      const err = new Error('MAIN_FAULT main/renderThumbnail @generated-line-42');
      err.stack = `Error: MAIN_FAULT\n    at renderThumbnail (${fileBase}:42:6)\n    at Object.runRenderFault (${fileBase}:55:10)`;
      throw err;
    },
  };
}

function makeBuilds(overrides = {}) {
  return [
    {
      id: 'A', fp: FP_A, workerUrl: '/web/workers/thumb-a.bundle.js', mainUrl: '/web/mains/main-a.bundle.js',
      workerEntry: 'thumb-worker/renderThumbnail', mainEntry: 'main/renderThumbnail',
      mainFileBase: 'main-a.bundle.js', headlineLine: 42,
      switchAtMs: 10, mainFaultAtMs: 5,
      workerJobs: [
        { jobId: 'A-ok', seed: 1, width: 40, height: 20, target: 10, delayMs: 0 },
        { jobId: 'A-late', injectFault: 'renderThumbnail', delayMs: 60 },
      ],
      ...overrides.A,
    },
    {
      id: 'B', fp: FP_B, workerUrl: '/web/workers/thumb-b.bundle.js', mainUrl: '/web/mains/main-b.bundle.js',
      workerEntry: 'thumb-worker/renderThumbnail', mainEntry: 'main/renderThumbnail',
      mainFileBase: 'main-b.bundle.js', headlineLine: 42,
      switchAtMs: 0, mainFaultAtMs: 5,
      workerJobs: [
        { jobId: 'B-ok', seed: 2, width: 40, height: 20, target: 10, delayMs: 0 },
        { jobId: 'B-fault', injectFault: 'renderThumbnail', delayMs: 20 },
      ],
      ...overrides.B,
    },
  ];
}

test('端到端编排：A 旧 worker#42 晚于 B worker#42 到达；每份报告按所属构建盖章', async () => {
  const sent = [];
  const scenario = createPreviewScenario({
    builds: makeBuilds(),
    createWorker: (url) => new FakeWorker(url),
    loadMainAction: async (build) => ({ ...fakeMainAction(build.mainFileBase), fp: build.fp }),
    sendReport: async (report, meta) => { sent.push({ report: { ...report }, meta }); },
  });

  const controller = scenario.run();
  const done = await controller.whenHeadline(2000);
  assert.equal(done.timeout, undefined); // 四个 headline 全部出现，非超时

  const reports = scenario.state.reports;
  assert.equal(reports.length, 4, `应只有 4 条 headline 报告，实际 ${reports.length}`);
  assert.deepEqual(reports.map((r) => ({ ...r })), [
    { fp: FP_A, entry: 'main/renderThumbnail', line: 42 },       // A 主线程 ~5ms
    { fp: FP_B, entry: 'main/renderThumbnail', line: 42 },       // B 主线程 ~15ms（换版后）
    { fp: FP_B, entry: 'thumb-worker/renderThumbnail', line: 42 }, // B worker ~30ms
    { fp: FP_A, entry: 'thumb-worker/renderThumbnail', line: 42 }, // A 旧 worker ~60ms 最晚
  ]);

  // 关键反串版断言：A 旧线程报错时激活版本已是 B，但报告指纹仍是 A。
  assert.equal(scenario.state.activeBuildId, 'B');
  const aWorkerMeta = scenario.state.reportMeta.find((m) => m.channel === 'worker' && m.buildId === 'A');
  assert.equal(aWorkerMeta.eventLineno, 42);
  assert.equal(aWorkerMeta.lineSource, 'error-event-lineno');
  const aWorkerReport = reports.find((r) => r.fp === FP_A && r.entry === 'thumb-worker/renderThumbnail');
  assert.ok(aWorkerReport);

  // 外发载荷严格三字段，且收集器收到的就是这些对象。
  for (const r of reports) assert.deepEqual(Object.keys(r).sort(), ['entry', 'fp', 'line']);
  assert.equal(sent.length, 4);
  assert.deepEqual(sent.map((s) => s.report), reports);

  // 正常作业产生了缩略图结果（真实计算路径在浏览器中由 bundle 完成，这里验证编排收集）。
  assert.equal(scenario.state.tileResults.length, 2);
});

test('边界：Worker 错误事件缺少 lineno 时回退到约定生成行并记录来源', async () => {
  class NoLineWorker extends FakeWorker {
    postMessage(msg) {
      for (const job of msg.jobs ?? []) {
        if (job.injectFault) {
          globalThis.setTimeout(() => this.listeners.error.forEach((fn) => fn({ message: 'weird error', filename: this.url })), 5);
        }
      }
    }
  }
  const builds = makeBuilds();
  const scenario = createPreviewScenario({
    builds,
    createWorker: (url) => new NoLineWorker(url),
    loadMainAction: async () => ({ runRenderFault: () => { throw new Error('no-main'); } }),
    sendReport: async () => {},
  });
  // 只手动启动 A（不 run 整线，避免触发 B 的换版定时器）。
  await scenario.startBuild(builds[0]);
  await new Promise((r) => globalThis.setTimeout(r, 60));
  const aWorker = scenario.state.reports.find((r) => r.entry === 'thumb-worker/renderThumbnail');
  assert.equal(aWorker.line, 42);
  const meta = scenario.state.reportMeta.find((m) => m.channel === 'worker');
  assert.equal(meta.lineSource, 'fallback');
  assert.equal(meta.eventLineno, null);
});

test('边界：缺少注入依赖或未知切换目标时快速失败', async () => {
  assert.throws(() => createPreviewScenario({ builds: makeBuilds(), loadMainAction: async () => ({}) }), /createWorker/);
  assert.throws(() => createPreviewScenario({ builds: [makeBuilds()[0]], createWorker: () => new FakeWorker('x'), loadMainAction: async () => ({}) }), /builds must contain/);
  const scenario = createPreviewScenario({
    builds: makeBuilds(), createWorker: (u) => new FakeWorker(u), loadMainAction: async () => ({ runRenderFault() {} }), sendReport: async () => {},
  });
  await assert.rejects(() => scenario.switchTo('C'), /unknown build/);
});
