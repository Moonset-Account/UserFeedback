/**
 * verify.test.mjs — 等价于 src/verify-cli.mjs 的可执行核验（node:test 通道）
 * 临时启动两台本地服务器（清理后 / 清理前），完成双顺序预检与缺席资源对照后退出。
 */
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { startServer } from '../server.mjs';
import { runPrecheck, resetStats, getStats } from '../precheck-engine.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const WS = join(HERE, '..', '..');

let cleanInstance;
let cleanBase;
let beforeInstance;
let beforeBase;

before(async () => {
  cleanInstance = await startServer({ port: 0, root: join(WS, 'publish') });
  cleanBase = `http://127.0.0.1:${cleanInstance.port}`;
  beforeInstance = await startServer({ port: 0, root: join(WS, 'publish-before-clean') });
  beforeBase = `http://127.0.0.1:${beforeInstance.port}`;
});

after(async () => {
  await Promise.allSettled([cleanInstance?.server.close(), beforeInstance?.server.close()]);
});

test('CLI 核验：两种子站顺序均 64 引用全对、回源恰好 8 次、缺席资源 404', async () => {
  for (const order of [
    ['site-a', 'site-b'],
    ['site-b', 'site-a'],
  ]) {
    await resetStats(cleanBase);
    const result = await runPrecheck({ baseUrl: cleanBase, siteOrder: order, cache: 'no-store' });
    const stats = await getStats(cleanBase);

    assert.equal(result.totalReferences, 64);
    assert.equal(result.totalPassed, 64);
    assert.equal(result.totalFailed, 0);
    assert.equal(result.originBodyResponsesTotal, 8);
    assert.equal(result.withinOriginLimit, true);
    assert.equal(result.allForbiddenAbsent, true);
    assert.equal(stats.originBodyResponses, 8);
    for (const r of result.perSite) {
      assert.equal(r.totalReferences, 32);
      assert.equal(r.uniqueAddresses, 4);
      assert.equal(r.originBodyResponses, 4);
      assert.ok(r.forbiddenChecks.every((c) => c.status === 404));
    }
  }
});

test('CLI 核验：清理前样例 4 个缺席资源为 200，清理后同路径为 404', async () => {
  const forbidden = [
    'site-a/internal/widget.js',
    'site-a/experiments/widget.experimental.js',
    'site-b/internal/widget.js',
    'site-b/experiments/widget.experimental.js',
  ];
  for (const p of forbidden) {
    const rBefore = await fetch(`${beforeBase}/${p}`);
    const rAfter = await fetch(`${cleanBase}/${p}`);
    assert.equal(rBefore.status, 200);
    assert.equal(rAfter.status, 404);
  }
});
