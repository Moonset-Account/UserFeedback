// 浏览器端测试运行器：
// 1) 执行与 Node 完全相同的同构逻辑套件（内存适配器 + 可控时钟）；
// 2) 再执行真实持久化套件（IndexedDB + localStorage + 同源 iframe 页面，
//    iframe 移除即真实触发 pagehide，覆盖题面“关闭旧页”场景）。
import { suite as logicSuite, assert } from './shared-suite.js';
import { IDBStorageAdapter } from '../src/adapters/idb.js';
import {
  LocalRegistryBackend,
  resetAllPersistentState,
} from '../src/adapters/local-storage.js';
import { DiagCache, STORE_RESOURCES, STORE_UNITS } from '../src/core/cache.js';
import { HolderRegistry } from '../src/core/registry.js';
import { sanitizeLocation } from '../src/core/minimize.js';
import { summarizeTimings } from '../src/core/util.js';

const PAGE_URL = '/page.html';
let requestSeq = 0;

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function createFrame(pageId, version) {
  const frame = document.createElement('iframe');
  frame.dataset.pageId = pageId;
  frame.src = `${PAGE_URL}?page=${encodeURIComponent(pageId)}&version=${encodeURIComponent(version)}`;
  document.getElementById('frameStage').appendChild(frame);
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`页面 ${pageId} 启动超时`)), 8000);
    window.addEventListener('message', function onReady(event) {
      if (event.origin !== location.origin) return;
      if (event.data && event.data.channel === 'diag-page-ready' && event.data.pageId === pageId) {
        clearTimeout(timer);
        window.removeEventListener('message', onReady);
        resolve(frame);
      }
    });
  });
}

function rpc(frame, action, payload) {
  const requestId = `req-${++requestSeq}`;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`RPC ${action} 超时`)), 8000);
    window.addEventListener('message', function onMessage(event) {
      if (event.origin !== location.origin) return;
      const data = event.data;
      if (!data || data.channel !== 'diag-rpc' || data.requestId !== requestId) return;
      clearTimeout(timer);
      window.removeEventListener('message', onMessage);
      if (data.ok) resolve(data.result);
      const error = new Error(data.error.message);
      error.code = data.error.code;
      error.name = data.error.name;
      reject(error);
    });
    frame.contentWindow.postMessage(
      { channel: 'diag-rpc', requestId, action, payload: payload || {} },
      location.origin
    );
  });
}

function removeFrame(frame) {
  // 真实卸载：浏览器同步派发 pagehide，页面应用在其中摘除持有登记。
  frame.parentElement.removeChild(frame);
}

async function freshEnv() {
  const storage = new IDBStorageAdapter();
  const registryBackend = new LocalRegistryBackend();
  await resetAllPersistentState(storage, registryBackend);
  document.getElementById('frameStage').innerHTML = '';
  return { storage, registryBackend };
}

// ---- 真实持久化用例 ----
const browserSuite = [
  {
    name: '浏览器/真实存储：两版页面打开后为八份资料、八个私有单元',
    async run() {
      const env = await freshEnv();
      const oldFrame = await createFrame('frame-old', 'old-1.0');
      const newFrame = await createFrame('frame-new', 'new-2.0');
      const oldStats = await rpc(oldFrame, 'stats');
      const newStats = await rpc(newFrame, 'stats');
      assert.eq(oldStats.cache.totals.resourceCount, 8);
      assert.eq(newStats.cache.totals.unitCount, 8);
      assert.eq(newStats.holders.heldVersions, ['old-1.0', 'new-2.0']);
      assert.ok(
        (await env.storage.count(STORE_RESOURCES)) === 8 &&
          (await env.storage.count(STORE_UNITS)) === 8,
        'IndexedDB 内实际条目数为 8/8'
      );
    },
  },
  {
    name: '浏览器/真实存储：清理构建缓存后两版页面仍能定位，资料随后补建',
    async run() {
      const env = await freshEnv();
      const oldFrame = await createFrame('frame-old', 'old-1.0');
      const newFrame = await createFrame('frame-new', 'new-2.0');

      const cleared = await rpc(oldFrame, 'clearBuildCache');
      assert.eq(cleared.clearedResources, 8);
      assert.eq(cleared.unitsPreserved, 8);
      assert.eq(await env.storage.count(STORE_RESOURCES), 0);
      assert.eq(await env.storage.count(STORE_UNITS), 8);

      const oldSamples = await rpc(oldFrame, 'samples');
      const newSamples = await rpc(newFrame, 'samples');
      const oldLocation = await rpc(oldFrame, 'locate', {
        unitId: oldSamples[0].unitId,
        line: oldSamples[0].line,
        column: oldSamples[0].column,
      });
      const newLocation = await rpc(newFrame, 'locate', {
        unitId: newSamples[0].unitId,
        line: newSamples[0].line,
        column: newSamples[0].column,
      });
      assert.ok(sanitizeLocation(oldLocation).exact, '旧版清缓存后仍精确命中');
      assert.ok(sanitizeLocation(newLocation).exact, '新版清缓存后仍精确命中');

      // 任一页面再触发一次建版（例如刷新视图后的 ensureVersion 路径）即可补回资料。
      const cache = new DiagCache(env.storage);
      await cache.ensureVersion('old-1.0');
      await cache.ensureVersion('new-2.0');
      assert.eq(await env.storage.count(STORE_RESOURCES), 8);
      assert.eq(await env.storage.count(STORE_UNITS), 8);
    },
  },
  {
    name: '浏览器/真实页面关闭：移除旧页 iframe 后旧版四单元消失、资料保留、新版仍可定位',
    async run() {
      const env = await freshEnv();
      const oldFrame = await createFrame('frame-old', 'old-1.0');
      const newFrame = await createFrame('frame-new', 'new-2.0');

      removeFrame(oldFrame); // 触发真实 pagehide -> 同步摘除旧页持有登记
      // 新版页面的 storage 事件收敛 + 测试侧主动收敛双保险。
      const cache = new DiagCache(env.storage);
      const holderRegistry = new HolderRegistry(env.registryBackend);
      await sleep(300);
      const backend = env.registryBackend.read();
      assert.ok(!backend.holders['frame-old'], '旧页登记已从 localStorage 摘除');
      const held = holderRegistry.snapshot().heldVersions;
      await cache.reconcile(held);

      assert.eq(await env.storage.count(STORE_RESOURCES), 8, '八份资料仍在持久缓存');
      assert.eq(await env.storage.count(STORE_UNITS), 4, '只剩新版四份定位表');
      const unitKeys = await env.storage.keys(STORE_UNITS);
      assert.ok(unitKeys.every((key) => key.startsWith('new-2.0:')), '剩余定位表均属新版');

      const samples = await rpc(newFrame, 'samples');
      const location = await rpc(newFrame, 'locate', {
        unitId: samples[0].unitId,
        line: samples[0].line,
        column: samples[0].column,
      });
      assert.eq(location.version, 'new-2.0', '新页面实际执行的单元仍能定位');

      const stats = await rpc(newFrame, 'stats');
      assert.ok(stats.cache.totals.unitCount <= 4, '稳定后定位表不超过四份');
      assert.eq(stats.holders.heldVersions, ['new-2.0']);
    },
  },
  {
    name: '浏览器/防御：跨版本读取私有单元被 ACCESS_DENIED 拒绝',
    async run() {
      await freshEnv();
      const oldFrame = await createFrame('frame-old', 'old-1.0');
      await createFrame('frame-new', 'new-2.0');
      let code = null;
      try {
        await rpc(oldFrame, 'probe', { version: 'new-2.0', unitId: 'diag-unit-1' });
      } catch (error) {
        code = error.code;
      }
      assert.eq(code, 'ACCESS_DENIED');
    },
  },
  {
    name: '浏览器/版本次序：页面切换版本后按实际持有版本核对',
    async run() {
      const env = await freshEnv();
      const frame = await createFrame('frame-switch', 'old-1.0');
      await rpc(frame, 'switchVersion', { version: 'new-2.0' });
      const statsAfterSwitch = await rpc(frame, 'stats');
      assert.eq(statsAfterSwitch.heldVersion, 'new-2.0');
      assert.eq(statsAfterSwitch.holders.heldVersions, ['new-2.0']);
      const reconcile = await rpc(frame, 'reconcile');
      assert.eq(reconcile.heldVersions, ['new-2.0']);
      assert.eq(reconcile.purged, [{ version: 'old-1.0', removedUnitCount: 4 }]);
      assert.eq(await env.storage.count(STORE_UNITS), 4);
      assert.ok((await env.storage.keys(STORE_UNITS)).every((key) => key.startsWith('new-2.0:')));
    },
  },
  {
    name: '浏览器/边界：关闭动作幂等，关闭后 RPC 动作返回错误而不破坏缓存',
    async run() {
      const env = await freshEnv();
      const frame = await createFrame('frame-close', 'new-2.0');
      const first = await rpc(frame, 'close');
      assert.eq(first.purged, [{ version: 'new-2.0', removedUnitCount: 4 }]);
      const second = await rpc(frame, 'close');
      assert.eq(second.alreadyClosed, true);
      let failedAsExpected = false;
      try {
        await rpc(frame, 'locate', { unitId: 'diag-unit-1', line: 2, column: 0 });
      } catch (error) {
        failedAsExpected = error.message.includes('已关闭');
      }
      assert.ok(failedAsExpected, '关闭后定位被拒绝');
      assert.eq(await env.storage.count(STORE_RESOURCES), 4, '资料仍保留');
    },
  },
  {
    name: '浏览器/性能：真实 IndexedDB 下 300 次定位 p95 有界且缓存不膨胀',
    async run() {
      const env = await freshEnv();
      const frame = await createFrame('frame-perf', 'new-2.0');
      const samples = await rpc(frame, 'samples');
      const timings = [];
      for (let i = 0; i < 300; i++) {
        const start = performance.now();
        await rpc(frame, 'locate', {
          unitId: samples[0].unitId,
          line: samples[0].line,
          column: samples[0].column,
        });
        timings.push(performance.now() - start);
      }
      const summary = summarizeTimings(timings);
      assert.ok(summary.p95 < 20, `含 RPC 的定位 p95=${summary.p95.toFixed(2)}ms 应小于 20ms`);
      assert.eq(await env.storage.count(STORE_UNITS), 4);
      assert.eq(await env.storage.count(STORE_RESOURCES), 4);
      return summary;
    },
  },
];

async function runAll() {
  const results = [];
  const all = [
    ...logicSuite.map((testCase) => ({ ...testCase, layer: '逻辑同构' })),
    ...browserSuite.map((testCase) => ({ ...testCase, layer: '浏览器真实存储' })),
  ];
  for (const testCase of all) {
    const start = performance.now();
    try {
      const detail = await testCase.run();
      results.push({
        name: testCase.name,
        layer: testCase.layer,
        ok: true,
        ms: performance.now() - start,
        detail,
      });
    } catch (error) {
      results.push({
        name: testCase.name,
        layer: testCase.layer,
        ok: false,
        ms: performance.now() - start,
        error: { message: error.message, stack: error.stack },
      });
    }
    render(results);
  }
  // 结束后清理测试 iframe，但保留最终缓存以便人工查看。
  document.getElementById('frameStage').innerHTML = '';
  return results;
}

function render(results) {
  const passed = results.filter((item) => item.ok).length;
  const failed = results.length - passed;
  const summary = document.getElementById('testSummary');
  summary.textContent = `已执行 ${results.length} 项：通过 ${passed}，失败 ${failed}`;
  summary.className = failed ? 'fail' : 'pass';

  const tbody = document.querySelector('#testResults tbody');
  tbody.innerHTML = results
    .map(
      (item) => `
      <tr class="${item.ok ? 'pass' : 'fail'}">
        <td>${item.ok ? '✔' : '✘'}</td>
        <td>${item.layer}</td>
        <td>${item.name}</td>
        <td>${item.ms.toFixed(1)}ms</td>
        <td>${
          item.ok
            ? `<pre>${item.detail ? JSON.stringify(item.detail, null, 2) : ''}</pre>`
            : `<pre>${item.error.message}\n${(item.error.stack || '').split('\n').slice(0, 4).join('\n')}</pre>`
        }</td>
      </tr>`
    )
    .join('');
}

document.getElementById('btnRun').addEventListener('click', () => {
  document.getElementById('btnRun').disabled = true;
  runAll()
    .then((results) => {
      const failed = results.filter((item) => !item.ok).length;
      document.getElementById('testSummary').textContent += failed
        ? ' —— 存在失败用例'
        : ' —— 全部通过';
    })
    .finally(() => {
      document.getElementById('btnRun').disabled = false;
    });
});
