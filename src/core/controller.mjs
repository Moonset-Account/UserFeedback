// 主线程编排器：为每个打开的模式创建一个全新的模块工作线程，
// 汇总线程上报的输出、首响指标与 Resource Timing，并对照题面预算核验。
import {
  MODES,
  ALL_MODE_KEYS,
  assertModes,
  assertInputCount,
  buildInputs,
  expectedModeBytes,
  eagerBaselineBytes,
  summarizeResources,
  loadedModeKeys,
} from './scenario.mjs';

const LAZY_WORKER_URL = '../workers/lazy-worker.mjs';
const EAGER_WORKER_URL = '../workers/eager-worker.mjs';

function makeRunId(prefix) {
  const random = Math.random().toString(36).slice(2, 10);
  return `${prefix}-${Date.now().toString(36)}-${random}`;
}

function spawnWorker(url) {
  return new Worker(url, { type: 'module' });
}

function runOneWorker(worker, message) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      worker.terminate();
      reject(new Error('worker 响应超时（5s）'));
    }, 5000);
    worker.onmessage = (event) => {
      const reply = event.data;
      if (reply.runId !== message.runId) return;
      clearTimeout(timer);
      if (reply.type === 'error') {
        reject(new Error(reply.message));
        return;
      }
      resolve(reply);
    };
    worker.onerror = (event) => {
      clearTimeout(timer);
      reject(new Error(event.message || 'worker 发生错误'));
    };
    worker.postMessage(message);
  });
}

function sumBodyBytes(summary) {
  let total = 0;
  for (const script of Object.keys(summary)) {
    for (const entry of summary[script]) {
      // 优先使用解码正文大小；冷访问 URL 带令牌，每次都是真实抓取。
      total += entry.decodedBodySize || entry.encodedBodySize || entry.transferSize || 0;
    }
  }
  return total;
}

async function runStrategy({ modes, inputCount, strategy, runPrefix }) {
  assertModes(modes);
  assertInputCount(inputCount);
  const inputs = buildInputs(inputCount);
  const runId = makeRunId(runPrefix);
  const workerUrl = strategy === 'eager' ? EAGER_WORKER_URL : LAZY_WORKER_URL;
  const workers = modes.map(() => spawnWorker(workerUrl));
  const scenarioStart = performance.now();
  try {
    const replies = await Promise.all(
      workers.map((worker, index) =>
        runOneWorker(worker, {
          type: 'run',
          runId,
          mode: modes[index],
          inputs,
        }),
      ),
    );
    const scenarioEnd = performance.now();
    const allEntries = replies.flatMap((reply) => reply.resources || []);
    const summary = summarizeResources(allEntries);
    const loaded = loadedModeKeys(summary);
    const observedBytes = sumBodyBytes(summary);
    const expectedBytes = expectedModeBytes(modes);
    const perMode = {};
    for (const reply of replies) {
      perMode[reply.mode] = {
        outputCount: reply.outputs.length,
        firstResponseMs: reply.metrics.firstResponseMs,
        loadMs: reply.metrics.loadMs,
        sample: reply.outputs[0],
      };
    }
    return {
      runId,
      strategy,
      modes: [...modes],
      inputCount,
      perMode,
      resourceSummary: summary,
      loadedModeKeys: loaded,
      observedBytes,
      expectedBytes,
      eagerBaselineBytes: eagerBaselineBytes(modes.length),
      wallMs: scenarioEnd - scenarioStart,
    };
  } finally {
    for (const worker of workers) worker.terminate();
  }
}

export async function runLazy(modes, inputCount) {
  return runStrategy({ modes, inputCount, strategy: 'lazy', runPrefix: 'lazy' });
}

export async function runEager(modes, inputCount) {
  return runStrategy({ modes, inputCount, strategy: 'eager', runPrefix: 'eager' });
}

export function budgetFor(modes) {
  // 题面给定的两次冷访问上限（线程实际收到的脚本正文总量）。
  const key = [...modes].sort().join('+');
  const table = {
    'contour+screen': 5 * 1024,
    'screen+tone': 6 * 1024,
  };
  return table[key] ?? expectedModeBytes(modes);
}

export { MODES, ALL_MODE_KEYS };
