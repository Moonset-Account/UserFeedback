/**
 * verify-cli.mjs — 自包含核验：临时启动本地服务器，跑两种顺序的完整 CLI 预检后退出。
 * 与 run-precheck.mjs 走同一引擎与同一 HTTP 接口，仅免去手动常驻服务器。
 */
import { startServer } from './server.mjs';
import { runPrecheck, resetStats, getStats } from './precheck-engine.mjs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, '..');

const instance = await startServer({ port: 0, root: join(ROOT, 'publish') });
const base = `http://127.0.0.1:${instance.port}`;
console.log(`[verify] 临时服务器: ${base}（公开目录 publish/）`);

let failures = 0;
for (const order of [
  ['site-a', 'site-b'],
  ['site-b', 'site-a'],
]) {
  await resetStats(base);
  const result = await runPrecheck({ baseUrl: base, siteOrder: order, cache: 'no-store' });
  const stats = await getStats(base);

  console.log(`\n===== 顺序 ${order.join(' -> ')} =====`);
  for (const r of result.perSite) {
    console.log(
      `[${r.site}] 引用 ${r.totalReferences}（通过 ${r.passed}/失败 ${r.failed}），` +
      `唯一地址 ${r.uniqueAddresses}，回源 ${r.originBodyResponses}`
    );
    for (const c of r.forbiddenChecks) {
      console.log(`  缺席 ${c.kind} ${c.urlPath} -> HTTP ${c.status} (${c.ok ? 'OK' : 'FAIL'})`);
    }
  }
  console.log(
    `合计回源资源正文 ${result.originBodyResponsesTotal} 次（上限 8，` +
    `${result.withinOriginLimit ? '达标' : '超限'}）；服务端旁证 originBodyResponses=${stats.originBodyResponses}`
  );

  const ok =
    result.totalReferences === 64 &&
    result.totalPassed === 64 &&
    result.originBodyResponsesTotal === 8 &&
    result.allForbiddenAbsent &&
    stats.originBodyResponses === 8;
  if (!ok) failures += 1;
}

// 清理前样例：4 个缺席资源应可下载（对照实验）
const beforeInstance = await startServer({ port: 0, root: join(ROOT, 'publish-before-clean') });
const beforeBase = `http://127.0.0.1:${beforeInstance.port}`;
console.log(`\n===== 清理前样例对照（${beforeBase}）=====`);
const forbidden = [
  'site-a/internal/widget.js',
  'site-a/experiments/widget.experimental.js',
  'site-b/internal/widget.js',
  'site-b/experiments/widget.experimental.js',
];
for (const p of forbidden) {
  const rBefore = await fetch(`${beforeBase}/${p}`);
  const rAfter = await fetch(`${base}/${p}`);
  console.log(`${p}: 清理前 HTTP ${rBefore.status} / 清理后 HTTP ${rAfter.status}`);
  if (!(rBefore.status === 200 && rAfter.status === 404)) failures += 1;
}

instance.server.close();
beforeInstance.server.close();
console.log(`\n最终结论: ${failures === 0 ? '全部核验通过 PASS' : `${failures} 项失败 FAIL`}`);
process.exit(failures === 0 ? 0 : 1);
