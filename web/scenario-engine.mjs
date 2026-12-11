// 公开预览场景编排（同构核心）：
// 真实浏览器里 createWorker 就是 new Worker()、loadMainAction 注入 <script>；
// Node 测试可注入 FakeWorker / 假主包，对“旧版 A 晚于 B 报错、报告按各自指纹盖章”
// 做确定性的正常/边界测试。引擎本身不碰 DOM。

import { createWireReport } from '../shared/report-schema.mjs';
import { lineFromErrorEvent, parseGeneratedLineFromStack } from '../shared/diagnostic-core.mjs';

export const HEADLINE_KEYS = [
  { fp: 'fp-A-7c4a91e0a2', entry: 'thumb-worker/renderThumbnail', line: 42 },
  { fp: 'fp-B-2b8d55f7c1', entry: 'thumb-worker/renderThumbnail', line: 42 },
  { fp: 'fp-A-7c4a91e0a2', entry: 'main/renderThumbnail', line: 42 },
  { fp: 'fp-B-2b8d55f7c1', entry: 'main/renderThumbnail', line: 42 },
].map((r) => `${r.fp}\u0000${r.entry}\u0000${r.line}`);

function defaultSchedule(fn, ms) {
  return globalThis.setTimeout(fn, ms);
}
function defaultCancel(handle) {
  globalThis.clearTimeout(handle);
}

export function createPreviewScenario(deps) {
  const {
    builds,
    createWorker,
    loadMainAction,
    schedule = defaultSchedule,
    cancelSchedule = defaultCancel,
    now = () => Date.now(),
    emit = () => {},
    sendReport = async () => {},
  } = deps;

  if (!Array.isArray(builds) || builds.length < 2) throw new Error('builds must contain A and B');
  if (typeof createWorker !== 'function') throw new Error('createWorker injection required');
  if (typeof loadMainAction !== 'function') throw new Error('loadMainAction injection required');

  const state = {
    startedBuildIds: [],
    activeBuildId: null,
    reports: [], // 严格三字段外发报告，按实际到达顺序
    reportMeta: [], // 与 reports 平行的来源元信息（不进入外发载荷）
    tileResults: [],
    events: [],
    schedules: [],
    settled: false,
  };

  const headlineSet = new Set(HEADLINE_KEYS);
  let headlineResolve;
  const headlinePromise = new Promise((resolve) => { headlineResolve = resolve; });
  let headlineTimer = null;

  function log(event) {
    const stamped = { t: now(), ...event };
    state.events.push(stamped);
    try { emit(stamped); } catch { /* 监听器异常不影响场景 */ }
    return stamped;
  }

  function acceptReport(report, meta) {
    const wire = createWireReport(report); // 再次强制白名单校验
    state.reports.push(wire);
    state.reportMeta.push(meta);
    log({ type: 'report', report: wire, ...meta });
    Promise.resolve()
      .then(() => sendReport(wire, meta))
      .catch((err) => log({ type: 'transport-error', message: String(err?.message ?? err) }));
    const key = `${wire.fp}\u0000${wire.entry}\u0000${wire.line}`;
    if (headlineSet.has(key)) {
      headlineSet.delete(key);
      if (headlineSet.size === 0 && !state.settled) {
        state.settled = true;
        if (headlineTimer) cancelSchedule(headlineTimer);
        headlineResolve({ reports: [...state.reports] });
      }
    }
    return wire;
  }

  function handleWorkerError(build, errEvent) {
    // 关键：指纹/入口来自“该 Worker 所属构建”的闭包，而不是当前激活版本。
    // 因此换版后才到达的 A 旧线程错误，仍然盖 A 的指纹（不串到最新 B）。
    const line = lineFromErrorEvent(errEvent, build.headlineLine ?? 42);
    return acceptReport(
      { fp: build.fp, entry: build.workerEntry, line },
      {
        channel: 'worker',
        buildId: build.id,
        filename: errEvent?.filename ?? build.workerUrl,
        eventLineno: Number.isInteger(errEvent?.lineno) ? errEvent.lineno : null,
        lineSource: Number.isInteger(errEvent?.lineno) ? 'error-event-lineno' : 'fallback',
        message: errEvent?.message ?? null,
      },
    );
  }

  function scheduleMainFault(build, action) {
    const handle = schedule(() => {
      let result;
      try {
        result = action.runRenderFault();
        log({ type: 'main-unexpected-ok', buildId: build.id, result });
      } catch (err) {
        const parsed = parseGeneratedLineFromStack(err, build.mainFileBase ?? `main-${build.id.toLowerCase()}.bundle.js`, build.headlineLine ?? 42);
        acceptReport(
          { fp: build.fp, entry: build.mainEntry, line: parsed.line },
          {
            channel: 'main',
            buildId: build.id,
            filename: build.mainUrl,
            lineSource: parsed.source,
            stackLine: parsed.line,
            message: String(err?.message ?? err),
          },
        );
      }
    }, build.mainFaultAtMs ?? 500);
    state.schedules.push(handle);
  }

  async function startBuild(build) {
    state.activeBuildId = build.id;
    if (!state.startedBuildIds.includes(build.id)) state.startedBuildIds.push(build.id);
    log({ type: 'build-start', buildId: build.id, fp: build.fp });

    const worker = createWorker(build.workerUrl);
    worker.addEventListener('error', (errEvent) => handleWorkerError(build, errEvent));
    worker.addEventListener('message', (messageEvent) => {
      const data = messageEvent?.data ?? messageEvent;
      if (!data || typeof data !== 'object') return;
      if (data.type === 'ready') log({ type: 'worker-ready', buildId: build.id, fp: data.buildFp, entry: data.entry });
      if (data.type === 'thumb') {
        state.tileResults.push({ buildId: build.id, jobId: data.jobId, width: data.width, height: data.height, bytes: data.bytes });
        log({ type: 'thumb', buildId: build.id, jobId: data.jobId, width: data.width, height: data.height, bytes: data.bytes });
      }
    });
    worker.postMessage({ type: 'start', buildId: build.id, jobs: build.workerJobs ?? [] });
    log({ type: 'worker-started', buildId: build.id, url: build.workerUrl, jobCount: (build.workerJobs ?? []).length });

    // 主线程同名动作（真实注入该构建的 main bundle 并调用）。
    try {
      const action = await loadMainAction(build);
      log({ type: 'main-loaded', buildId: build.id, fp: action?.fp, entry: action?.entry });
      if (action && typeof action.runRenderFault === 'function') scheduleMainFault(build, action);
    } catch (err) {
      log({ type: 'main-load-error', buildId: build.id, message: String(err?.message ?? err) });
    }
    return worker;
  }

  async function switchTo(buildId) {
    const build = builds.find((b) => b.id === buildId);
    if (!build) throw new Error(`unknown build ${buildId}`);
    log({ type: 'switch', from: state.activeBuildId, to: buildId });
    return startBuild(build);
  }

  function run() {
    const [a, b] = builds;
    // 冷开：先启动 A；换版定时器在 A 的配置上声明（默认 1100ms）。
    const switchHandle = schedule(() => { void switchTo(b.id); }, a.switchAtMs ?? 1100);
    state.schedules.push(switchHandle);
    void startBuild(a);
    return {
      whenHeadline: (timeoutMs = 9000) => Promise.race([
        headlinePromise,
        new Promise((resolve) => {
          headlineTimer = schedule(() => resolve({ reports: [...state.reports], timeout: true }), timeoutMs);
          state.schedules.push(headlineTimer);
        }),
      ]),
    };
  }

  return { state, run, startBuild, switchTo, whenHeadline: () => headlinePromise };
}
