/**
 * 独立浏览器矩阵核验入口（不依赖 node:test）：
 *   node tools/browser-check.mjs
 * 可选环境变量：PORT（服务端口，默认 8123）、CHROME_BIN（Chrome 路径）。
 *
 * 退出码 0 = 全部场景三方计数一致且对照模式如期复现问题；非 0 = 存在失败。
 */
import { startServer, resetStats, getStats } from '../server.js';
import { SCENARIOS } from '../public/js/core.js';
import { findChrome, launchChrome, runScenario } from './cdp-browser.mjs';

const chromeBin = findChrome();
if (!chromeBin) {
  console.error('✗ 未找到 Chrome/Chromium。可设置 CHROME_BIN=/path/to/Chrome 后重试。');
  process.exit(2);
}

const port = Number(process.env.PORT || 8123);
const srv = await startServer({ port, silent: false });
const driver = await launchChrome(chromeBin);
let failures = 0;

function check(name, ok, detail = '') {
  console.log(`  ${ok ? '✓' : '✗'} ${name}${detail ? ` — ${detail}` : ''}`);
  if (!ok) failures += 1;
}

try {
  console.log(`\n浏览器: ${chromeBin}`);
  console.log(`入口:   ${srv.baseUrl}/?scenario=sample\n`);

  for (const sc of SCENARIOS) {
    resetStats();
    const out = await runScenario(driver, srv.baseUrl, sc.id, 'correct');
    const stats = getStats();
    const exp = sc.expect;
    const snap = out.snapshot;

    console.log(`\n[${sc.id}] ${sc.label}`);
    check('相位', snap.phase === (exp.status === 'empty' ? 'ended' : 'ready'), snap.phase);
    check('DOM 卡号', JSON.stringify(snap.cards) === JSON.stringify(exp.cardNos), `[${snap.cards}]`);
    check('服务端缩略图响应数', stats.thumbResponses === exp.thumbResponses, `实际 ${stats.thumbResponses} / 期望 ${exp.thumbResponses}`);
    check('CDP 缩略图响应数', out.cdp.thumbResponses.length === exp.thumbResponses, `实际 ${out.cdp.thumbResponses.length}`);
    check('服务端索引页数', stats.indexPages.length === exp.indexPages, `pages=[${stats.indexPages}]`);
    check('CDP 索引响应数', out.cdp.indexResponses.length === exp.indexPages, `实际 ${out.cdp.indexResponses.length}`);
    check('缩略图均 4096B', out.cdp.thumbResponses.every((r) => r.status === 200 && Number(r.contentLength) === 4096));
    check('页面自检全过', snap.report?.invariant?.allPass === true, snap.verdict);
    check('无失败请求', out.cdp.failed.length === 0, JSON.stringify(out.cdp.failed));
  }

  resetStats();
  const buggy = await runScenario(driver, srv.baseUrl, 'sample', 'buggy');
  const bStats = getStats();
  console.log('\n[buggy/sample] 对照模式（应多下载）');
  check('最终卡号仍为 [35,36]', JSON.stringify(buggy.snapshot.cards) === '[35,36]', JSON.stringify(buggy.snapshot.cards));
  check('提前渲染 28 个带图行', buggy.snapshot.eagerRows === 28, String(buggy.snapshot.eagerRows));
  check('服务端缩略图响应 >= 28', bStats.thumbResponses >= 28, `实际 ${bStats.thumbResponses}`);
  check('计数不变量被判失败', buggy.snapshot.report?.invariant?.thumbCountEqualsVisible === false);
} catch (err) {
  console.error('\n核验执行异常:', err);
  failures += 1;
} finally {
  await driver.close().catch(() => {});
  await srv.close().catch(() => {});
}

console.log(`\n${failures === 0 ? '✅ 浏览器矩阵全部通过' : `❌ ${failures} 项检查失败`}`);
process.exit(failures === 0 ? 0 : 1);
