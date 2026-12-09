// 懒加载模块工作线程：
// - 每个线程只服务一种模式；
// - 模式处理脚本在收到首个任务时才通过动态 import() 拉取（代码分割）；
// - 未打开的模式永远不会被该线程 import，因此不产生网络请求、不参与首次响应。
import { MODES, INPUT_MIN, INPUT_MAX } from '../core/scenario.mjs';

// 平台判定：浏览器专用 Worker 全局自带函数式 postMessage 且无 window；
// Node worker_threads 中 postMessage 不是全局函数，消息经 parentPort 收发。
const isNode = typeof globalThis.postMessage !== 'function';
const bootAt = (typeof performance !== 'undefined' ? performance.now() : Date.now());

const modeApi = {
  current: null,
  loadStartedAt: 0,
  loadEndedAt: 0,
};

function collectModeResources() {
  if (typeof performance === 'undefined' || typeof performance.getEntriesByType !== 'function') {
    return []; // Node 环境不提供模块 import 的 Resource Timing
  }
  return performance
    .getEntriesByType('resource')
    .filter((entry) => entry.name.includes('/modes/'))
    .map((entry) => ({
      name: entry.name,
      transferSize: entry.transferSize,
      encodedBodySize: entry.encodedBodySize,
      decodedBodySize: entry.decodedBodySize,
      duration: entry.duration,
    }));
}

async function loadMode(modeKey, runId) {
  if (modeApi.current && modeApi.current.MODE_KEY === modeKey) {
    return modeApi.current;
  }
  const spec = MODES[modeKey];
  if (!spec) {
    throw new Error(`worker 收到未知模式：${String(modeKey)}`);
  }
  modeApi.loadStartedAt = performance.now();
  // 计算式 specifier + 冷访问令牌：浏览器按独立 URL 发起真实抓取，
  // 避免 HTTP 缓存把 transferSize 记成 0，便于核验“冷访问”预算。
  const url = `../modes/${spec.script}?cold=${encodeURIComponent(runId)}`;
  const moduleApi = await import(url);
  modeApi.loadEndedAt = performance.now();
  modeApi.current = moduleApi;
  return moduleApi;
}

async function handleRequest(message) {
  const { type, mode, inputs, runId } = message;
  if (type === 'boot') {
    return {
      type: 'report',
      runId,
      mode,
      bootMs: bootAt,
      resources: collectModeResources(),
    };
  }
  if (type !== 'run') {
    throw new Error(`worker 收到未知消息类型：${String(type)}`);
  }
  if (!Array.isArray(inputs) || inputs.length < INPUT_MIN || inputs.length > INPUT_MAX) {
    throw new Error(`输入数量超出 ${INPUT_MIN}–${INPUT_MAX} 范围：${inputs ? inputs.length : 'N/A'}`);
  }
  const startedAt = performance.now();
  const api = await loadMode(mode, runId);
  const outputs = inputs.map((input) => api.processInput(input));
  const finishedAt = performance.now();
  return {
    type: 'result',
    runId,
    mode,
    outputs,
    metrics: {
      inputCount: inputs.length,
      loadMs: modeApi.loadEndedAt - modeApi.loadStartedAt,
      processMs: finishedAt - startedAt,
      firstResponseMs: finishedAt - startedAt,
    },
    resources: collectModeResources(),
  };
}

if (isNode) {
  // Node 测试通道：通过 node:worker_threads 的 MessagePort 驱动同一套处理逻辑。
  const { parentPort } = await import('node:worker_threads');
  parentPort.on('message', (data) => {
    handleRequest(data)
      .then((reply) => parentPort.postMessage(reply))
      .catch((error) => parentPort.postMessage({
        type: 'error',
        runId: data && data.runId,
        mode: data && data.mode,
        message: error.message,
      }));
  });
} else {
  globalThis.addEventListener('message', (event) => {
    handleRequest(event.data)
      .then((reply) => globalThis.postMessage(reply))
      .catch((error) => {
        globalThis.postMessage({
          type: 'error',
          runId: event.data && event.data.runId,
          mode: event.data && event.data.mode,
          message: error.message,
        });
      });
  });
}
