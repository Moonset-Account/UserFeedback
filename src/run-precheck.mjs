/**
 * run-precheck.mjs — 命令行预检（零依赖，仅访问 localhost）
 *
 * 用法：node src/run-precheck.mjs [--port 8120]
 * 会分别以 site-a→site-b 与 site-b→site-a 两种顺序各跑一轮（每轮前重置统计），
 * 断言：64 个引用全部核对正确、回源资源正文请求 ≤ 8、4 个缺席资源均 404。
 */

import { runPrecheck, resetStats, getStats } from './precheck-engine.mjs';

const portArg = process.argv.indexOf('--port');
const PORT = portArg > -1 ? Number(process.argv[portArg + 1]) : 8120;
const BASE = `http://127.0.0.1:${PORT}`;

function printRound(label, result, serverStats) {
  console.log(`\n========== ${label} ==========`);
  for (const r of result.perSite) {
    console.log(
      `[${r.site}] 引用 ${r.totalReferences}（通过 ${r.passed} / 失败 ${r.failed}）` +
      `，唯一地址 ${r.uniqueAddresses}，本站回源 ${r.originBodyResponses} 次`
    );
    for (const c of r.forbiddenChecks) {
      console.log(
        `  缺席探测 ${c.kind}: ${c.urlPath} -> HTTP ${c.status} ` +
        `（${c.ok ? 'OK 不可下载' : 'FAIL 仍可下载!'}）`
      );
    }
  }
  console.log(
    `合计：引用 ${result.totalReferences}，通过 ${result.totalPassed}，` +
    `失败 ${result.totalFailed}；源站返回资源正文请求 ${result.originBodyResponsesTotal} 次 ` +
    `（上限 8，${result.withinOriginLimit ? '达标' : '超限!'}）`
  );
  console.log(
    `服务端旁证：200 响应总数 ${serverStats.status200Count}（含入口 HTML/工具请求），` +
    `其中资源正文 ${serverStats.originBodyResponses}`
  );
}

async function main() {
  let failures = 0;
  for (const order of [
    ['site-a', 'site-b'],
    ['site-b', 'site-a'],
  ]) {
    await resetStats(BASE);
    const result = await runPrecheck({ baseUrl: BASE, siteOrder: order, cache: 'no-store' });
    const serverStats = await getStats(BASE);
    printRound(`预检顺序 ${order.join(' -> ')}`, result, serverStats);

    const ok =
      result.totalReferences === 64 &&
      result.totalPassed === 64 &&
      result.totalFailed === 0 &&
      result.originBodyResponsesTotal === 8 &&
      result.withinOriginLimit &&
      result.allForbiddenAbsent &&
      serverStats.originBodyResponses === 8;
    if (!ok) failures += 1;
  }

  console.log(`\n结论：${failures === 0 ? '两轮顺序预检全部达标 PASS' : `存在 ${failures} 轮未达标 FAIL`}`);
  process.exit(failures === 0 ? 0 : 1);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
