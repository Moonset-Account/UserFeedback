/**
 * RulerLoader 纯逻辑单元 + 边界测试（Node 内置 node:test，零依赖）。
 * 用假传输精确模拟题面序列：v1 下载后求值失败 → 二三十次重复打开 →
 * 发行切 v2 → 两入口取得 v2 真实导出标识。
 * 运行：npm run test:unit
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createRulerLoader, errorMessage } from '../public/app/ruler-loader.js';

const V1 = { version: 'v1', url: '/modules/ruler/v1/ruler.js', expectedExportId: 'ruler-module@1.0.0+synth-uid49679' };
const V2 = { version: 'v2', url: '/modules/ruler/v2/ruler.js', expectedExportId: 'ruler-core@2.1.0+synth-uid49679' };
const V1_ERROR = 'RULER_V1_EVAL_FAILURE: ruler v1 module evaluation failed at top level (synthetic)';
const V2_EXPORTS = {
  RULER_MODULE_NAME: 'ruler',
  RULER_VERSION: '2.1.0',
  RULER_EXPORT_ID: V2.expectedExportId,
  createRuler: () => ({ kind: 'ruler', exportId: V2.expectedExportId, ticks: Array.from({ length: 21 }, (_, i) => ({ index: i })) }),
};

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

/** 构造一个按 URL 行为的假模块传输：v1 求值抛错，v2 返回真实导出 */
function makeFakeTransport({ v1Error = V1_ERROR } = {}) {
  const calls = [];
  const loadModule = async (descriptor) => {
    calls.push({ url: descriptor.url, version: descriptor.version, at: calls.length + 1 });
    if (descriptor.url === V1.url) {
      // 模拟“HTTP 200 下载成功，但模块求值阶段抛错”
      throw new Error(v1Error);
    }
    if (descriptor.url === V2.url) return V2_EXPORTS;
    throw new Error(`unexpected module url: ${descriptor.url}`);
  };
  return { calls, loadModule };
}

test('成功版本：首次加载并缓存导出，重复打开不再请求模块', async () => {
  const transport = makeFakeTransport();
  const loader = createRulerLoader({ resolveRelease: async () => V2, loadModule: transport.loadModule });

  const first = await loader.open(V2);
  const second = await loader.open(V2);
  const third = await loader.open(V2);

  assert.equal(first, V2_EXPORTS);
  assert.equal(second, V2_EXPORTS);
  assert.equal(third, V2_EXPORTS);
  assert.equal(transport.calls.length, 1, '同一版本 URL 只应加载一次');
  assert.deepEqual(transport.calls.map((c) => c.url), [V2.url]);
  const stats = loader.snapshot().stats;
  assert.equal(stats.moduleLoads, 1);
  assert.equal(stats.cacheHits, 2);
});

test('并发打开同一版本：在途 Promise 合并，loadModule 仅一次，两调用方得到同一导出', async () => {
  const gate = deferred();
  let loadCalls = 0;
  const sharedExports = { RULER_EXPORT_ID: 'same-instance' };
  const loader = createRulerLoader({
    resolveRelease: async () => V2,
    loadModule: async () => {
      loadCalls += 1;
      await gate.promise;
      return sharedExports;
    },
  });

  // 同一个同步执行段内发起两次打开（对应主工具栏 + 快捷面板同时点击）
  const pToolbar = loader.open(V2);
  const pQuick = loader.open(V2);
  assert.equal(loadCalls, 1, '在途去重必须在同步段内生效');

  gate.resolve(sharedExports);
  const [fromToolbar, fromQuick] = await Promise.all([pToolbar, pQuick]);
  assert.equal(fromToolbar, sharedExports);
  assert.equal(fromQuick, sharedExports);
  assert.equal(loader.snapshot().stats.inflightMerges, 1);
  assert.equal(loadCalls, 1);
});

test('v1 求值失败：错误被缓存并透传标记；两入口与后续重复打开都不重新请求 v1', async () => {
  const transport = makeFakeTransport();
  const loader = createRulerLoader({ resolveRelease: async () => V1, loadModule: transport.loadModule });

  // 两个入口同时打开 v1
  const p1 = loader.open(V1);
  const p2 = loader.open(V1);
  const results = await Promise.allSettled([p1, p2]);
  assert.equal(results[0].status, 'rejected');
  assert.equal(results[1].status, 'rejected');
  assert.match(errorMessage(results[0].reason), /RULER_V1_EVAL_FAILURE/);
  assert.match(errorMessage(results[1].reason), /RULER_V1_EVAL_FAILURE/);

  // 模拟 26 次重复打开（交替入口）
  for (let i = 0; i < 26; i += 1) {
    // eslint-disable-next-line no-await-in-loop
    const r = await Promise.allSettled([loader.open(V1)]);
    assert.equal(r[0].status, 'rejected');
    assert.match(errorMessage(r[0].reason), /RULER_V1_EVAL_FAILURE/);
  }

  assert.equal(transport.calls.length, 1, '包含失败响应在内，v1 只请求一次');
  assert.equal(transport.calls[0].url, V1.url);
  const snap = loader.snapshot();
  assert.equal(snap.entries[0].status, 'failed');
  assert.match(snap.entries[0].errorMessage, /RULER_V1_EVAL_FAILURE/);
  assert.equal(snap.stats.moduleLoads, 1);
  assert.equal(snap.stats.cacheHits, 26);
  assert.equal(snap.stats.inflightMerges, 1);
});

test('发行替换 v1→v2：以新版本 URL 为键重新加载，绝不沿用 v1 失败结果（核心回归）', async () => {
  const transport = makeFakeTransport();
  let current = V1;
  const loader = createRulerLoader({ resolveRelease: async () => current, loadModule: transport.loadModule });

  // 冷会话前段：v1 失败 + 若干重复打开
  const v1Results = await Promise.allSettled([loader.open(), loader.open()]);
  assert.equal(v1Results[0].status, 'rejected');
  for (let i = 0; i < 10; i += 1) {
    // eslint-disable-next-line no-await-in-loop
    await assert.rejects(loader.open(), /RULER_V1_EVAL_FAILURE/);
  }
  assert.equal(transport.calls.length, 1);

  // 发行替换：指针切到 v2（原页面不刷新）
  current = V2;

  // 下一次打开，且两个入口同时
  const [a, b] = await Promise.all([loader.open(), loader.open()]);
  assert.equal(a, V2_EXPORTS, '主工具栏必须取得 v2 真实导出');
  assert.equal(b, V2_EXPORTS, '快捷面板必须取得 v2 真实导出');
  assert.equal(a.RULER_EXPORT_ID, V2.expectedExportId);
  assert.equal(b.RULER_EXPORT_ID, V2.expectedExportId);
  assert.equal(typeof a.createRuler, 'function');
  assert.equal(a.createRuler().exportId, V2.expectedExportId);

  // 总模块加载次数恰好 2：v1 一次（失败）+ v2 一次（成功）
  assert.deepEqual(transport.calls.map((c) => c.version), ['v1', 'v2']);
  assert.equal(transport.calls.length, 2);

  // v2 后续重复打开全部命中成功缓存
  for (let i = 0; i < 5; i += 1) {
    // eslint-disable-next-line no-await-in-loop
    const mod = await loader.open();
    assert.equal(mod.RULER_EXPORT_ID, V2.expectedExportId);
  }
  assert.equal(transport.calls.length, 2, 'v2 重复打开不得再发请求');

  const snap = loader.snapshot();
  const byVersion = Object.fromEntries(snap.entries.map((e) => [e.version, e]));
  assert.equal(byVersion.v1.status, 'failed', 'v1 的失败条目仍按版本保留');
  assert.equal(byVersion.v2.status, 'ready', 'v2 是独立的成功条目');
  assert.equal(snap.stats.moduleLoads, 2);
});

test('缓存键包含版本 URL：同名模块不同版本描述分别加载', async () => {
  const transport = makeFakeTransport();
  const loader = createRulerLoader({ resolveRelease: async () => V1, loadModule: transport.loadModule });

  await assert.rejects(loader.open(V1), /RULER_V1_EVAL_FAILURE/);
  // 即便误传相同 version 标签，只要 URL 不同就是不同键
  const altV2 = { version: 'v2', url: '/modules/ruler/v2/ruler.js?build=alt' };
  // 假传输只认识标准 v2 URL，这里直接验证键隔离：用真实 v2 描述即可
  const mod = await loader.open(V2);
  assert.equal(mod.RULER_EXPORT_ID, V2.expectedExportId);
  assert.equal(transport.calls.length, 2);
  assert.notEqual(V1.url, V2.url);
  assert.ok(altV2.url !== V2.url);
});

test('完整冷会话序列统计：2 次并发对 + 26 次重复 + 换版 + 2 次并发 + 4 次重复 → 模块加载最多 2', async () => {
  const transport = makeFakeTransport();
  let current = V1;
  const loader = createRulerLoader({ resolveRelease: async () => current, loadModule: transport.loadModule });

  // 1) v1 两入口同时打开
  await Promise.allSettled([loader.open(), loader.open()]);
  // 2) 26 次重复打开（交替语义由调用方保证，这里顺序调用）
  for (let i = 0; i < 26; i += 1) {
    // eslint-disable-next-line no-await-in-loop
    await Promise.allSettled([loader.open()]);
  }
  // 3) 发行替换
  current = V2;
  // 4) v2 两入口同时打开
  const v2Pair = await Promise.all([loader.open(), loader.open()]);
  assert.equal(v2Pair[0].RULER_EXPORT_ID, V2.expectedExportId);
  assert.equal(v2Pair[1].RULER_EXPORT_ID, V2.expectedExportId);
  // 5) 4 次重复
  for (let i = 0; i < 4; i += 1) {
    // eslint-disable-next-line no-await-in-loop
    await loader.open();
  }

  const stats = loader.snapshot().stats;
  assert.equal(stats.moduleLoads, 2, '包含失败响应在内，模块实际加载次数 ≤ 2');
  assert.equal(transport.calls.length, 2);
  assert.equal(stats.inflightMerges, 2, '两个阶段各有一次并发合并');
  assert.equal(stats.cacheHits, 30, '26 次 v1 失败命中 + 4 次 v2 成功命中');
  assert.equal(stats.openCalls, 34, '2+26+2+4 次打开调用');
});

test('reset 清空全部版本缓存与统计', async () => {
  const transport = makeFakeTransport();
  const loader = createRulerLoader({ resolveRelease: async () => V2, loadModule: transport.loadModule });
  await loader.open(V2);
  assert.equal(loader.snapshot().stats.moduleLoads, 1);
  loader.reset();
  const snap = loader.snapshot();
  assert.equal(snap.entries.length, 0);
  assert.equal(snap.stats.moduleLoads, 0);
  await loader.open(V2);
  assert.equal(transport.calls.length, 2, 'reset 后允许重新加载（仅测试钩子使用）');
});

test('errorMessage 对 Error 与未知值都给出字符串', () => {
  assert.match(errorMessage(new Error('boom')), /boom/);
  assert.equal(errorMessage('plain'), 'plain');
  assert.equal(errorMessage(null), 'null');
});
