// 反模式对照工作线程（eager）：
// 顶层静态 import 全部三套模式脚本。即使读者只打开两种模式，
// 每个全新线程在启动时仍会拉走 1+2+4=7 KiB；两个线程合计 14 KiB。
// 本文件仅用于与懒加载方案做对照核验，不被主功能路径使用。
import * as contour from '../modes/contour.mjs';
import * as tone from '../modes/tone.mjs';
import * as screen from '../modes/screen.mjs';
import { MODES, INPUT_MIN, INPUT_MAX } from '../core/scenario.mjs';

// 平台判定：浏览器专用 Worker 全局自带函数式 postMessage；Node 通道走 parentPort。
const isNode = typeof globalThis.postMessage !== 'function';
const APIs = { contour, tone, screen };

function collectModeResources() {
  if (typeof performance === 'undefined' || typeof performance.getEntriesByType !== 'function') {
    return [];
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

async function handleRequest(message) {
  const { type, mode, inputs, runId } = message;
  if (type === 'boot') {
    return { type: 'report', runId, mode, resources: collectModeResources() };
  }
  if (type !== 'run') {
    throw new Error(`eager worker 收到未知消息类型：${String(type)}`);
  }
  const api = APIs[mode];
  if (!api) {
    throw new Error(`eager worker 收到未知模式：${String(mode)}`);
  }
  if (!Array.isArray(inputs) || inputs.length < INPUT_MIN || inputs.length > INPUT_MAX) {
    throw new Error(`输入数量超出 ${INPUT_MIN}–${INPUT_MAX} 范围：${inputs ? inputs.length : 'N/A'}`);
  }
  const startedAt = performance.now();
  const outputs = inputs.map((input) => api.processInput(input));
  const finishedAt = performance.now();
  return {
    type: 'result',
    runId,
    mode,
    outputs,
    metrics: {
      inputCount: inputs.length,
      loadMs: 0,
      processMs: finishedAt - startedAt,
      firstResponseMs: finishedAt - startedAt,
    },
    resources: collectModeResources(),
  };
}

if (isNode) {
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
