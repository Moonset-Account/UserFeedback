/**
 * 真实浏览器端到端测试（系统 Chrome + CDP，零第三方依赖）。
 * 运行：node --test test/browser.test.js  或  npm run test:browser
 * 也可直接运行矩阵核验：node tools/browser-check.mjs
 *
 * 对每个场景同时核对三方计数：
 *   1) 页面 DOM 卡号与 window.__swatch 报告；
 *   2) CDP Network.responseReceived 观察到的真实响应；
 *   3) Node 服务端 /__stats 地面真值。
 * 并额外运行公开样例的“对照模式”，证明测试能判别题述的提前下载缺陷。
 *
 * 若环境中没有 Chrome/Chromium，本文件所有测试显式 skip（不会伪造浏览器结果）。
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { startServer, resetStats, getStats } from '../server.js';
import { SCENARIOS } from '../public/js/core.js';
import { findChrome, launchChrome, runScenario } from '../tools/cdp-browser.mjs';

const chromeBin = findChrome();

test('浏览器矩阵：12 个场景的 DOM、CDP 网络与服务端计数三方一致', {
  skip: chromeBin ? false : '未找到 Chrome/Chromium；设置 CHROME_BIN 后可运行本真实浏览器测试',
  timeout: 180000,
}, async (t) => {
  assert.ok(chromeBin, '应有可用的 Chrome 可执行文件');
  console.log(`[browser] 使用浏览器: ${chromeBin}`);

  const srv = await startServer({ port: 0, silent: true });
  const driver = await launchChrome(chromeBin);
  t.after(async () => {
    await driver.close().catch(() => {});
    await srv.close().catch(() => {});
  });

  for (const sc of SCENARIOS) {
    await t.test(`场景 ${sc.id}（${sc.query}）`, async () => {
      resetStats();
      const out = await runScenario(driver, srv.baseUrl, sc.id, 'correct');
      const stats = getStats();
      const exp = sc.expect;
      const snap = out.snapshot;
      const report = snap.report;

      // 1) 页面相位与最终可见卡号。
      assert.equal(snap.phase, exp.status === 'empty' ? 'ended' : 'ready', `[${sc.id}] body phase`);
      assert.deepEqual(snap.cards, exp.cardNos, `[${sc.id}] DOM 显示卡号`);
      assert.equal(snap.cards.length, exp.thumbResponses, `[${sc.id}] 可见卡片数`);

      if (exp.status === 'empty') {
        assert.equal(snap.endHidden, false, `[${sc.id}] 无命中结束面板应可见`);
        assert.match(snap.endTitle, /无命中|检索结束/, `[${sc.id}] 明确结束文案`);
      } else {
        assert.equal(snap.endHidden, true, `[${sc.id}] 命中时结束面板应隐藏`);
        const roles = snap.cardRoles;
        assert.equal(roles[0], 'hit', `[${sc.id}] 第一张是命中项`);
        if (exp.cardNos.length === 2) {
          assert.equal(roles[1], 'successor', `[${sc.id}] 第二张是同页直接后继`);
        }
      }

      // 2) 服务端地面真值：缩略图响应数 === 可见张数；索引页严格为 0..n-1。
      assert.equal(stats.thumbResponses, exp.thumbResponses,
        `[${sc.id}] 服务端缩略图实际响应数应为 ${exp.thumbResponses}，实际 ${stats.thumbResponses}`);
      assert.equal(stats.indexPages.length, exp.indexPages, `[${sc.id}] 服务端索引页数`);
      assert.deepEqual(stats.indexPages, Array.from({ length: exp.indexPages }, (_, i) => i),
        `[${sc.id}] 索引页号序列不得越过首个命中页`);
      for (const [cardNo, count] of Object.entries(stats.thumbByCard)) {
        const expectedCount = exp.cardNos.includes(Number(cardNo)) ? 1 : 0;
        assert.equal(count, expectedCount, `[${sc.id}] 卡片 ${cardNo} 的缩略图响应次数`);
      }

      // 3) CDP 观察到的真实网络响应。
      assert.equal(out.cdp.thumbResponses.length, exp.thumbResponses,
        `[${sc.id}] CDP 缩略图响应数 ${out.cdp.thumbResponses.length} != ${exp.thumbResponses}`);
      assert.equal(out.cdp.indexResponses.length, exp.indexPages,
        `[${sc.id}] CDP 索引响应数 ${out.cdp.indexResponses.length} != ${exp.indexPages}`);
      assert.equal(out.cdp.failed.length, 0, `[${sc.id}] 不应有失败的网络请求: ${JSON.stringify(out.cdp.failed)}`);
      for (const rec of out.cdp.thumbResponses) {
        assert.equal(rec.status, 200, `[${sc.id}] 缩略图 HTTP 状态`);
        assert.equal(Number(rec.contentLength), 4096, `[${sc.id}] 缩略图应各为 4096 字节`);
      }
      for (const rec of out.cdp.indexResponses) {
        assert.equal(rec.status, 200, `[${sc.id}] 索引 HTTP 状态`);
      }

      // 4) 页面自身报告与自检。
      assert.ok(report, `[${sc.id}] window.__swatch.getReport() 存在`);
      assert.equal(report.mode, 'correct');
      assert.equal(report.visibleCount, exp.thumbResponses);
      assert.equal(report.thumbResourceCount, exp.thumbResponses,
        `[${sc.id}] 页面 Resource Timing 缩略图数 ${report.thumbResourceCount} != ${exp.thumbResponses}`);
      assert.equal(report.invariant.thumbCountEqualsVisible, true, `[${sc.id}] 页面计数不变量`);
      assert.equal(report.invariant.indexNotBeyondHitPage, true, `[${sc.id}] 索引未越页不变量`);
      assert.equal(report.invariant.domMatchesWindow, true);
      assert.equal(report.invariant.singleRuleOk, true);
      assert.equal(report.invariant.imagesDecoded, true, `[${sc.id}] 缩略图应解码成功`);
      assert.equal(report.invariant.allPass, true,
        `[${sc.id}] 页面自检应全过: ${JSON.stringify(report.checks.filter((c) => !c.ok), null, 2)}`);
      assert.match(snap.verdictClass, /pass/, `[${sc.id}] 核验横幅应为 pass`);

      console.log(`  ✓ ${sc.id}: 卡号 [${exp.cardNos.join(',') || '—'}] 缩略图 ${exp.thumbResponses} 份 / 索引 ${exp.indexPages} 页 / 可读 ${report.readableMs}ms`);
    });
  }

  // 5) 对照模式（刻意复现题述缺陷）：样例必须触发至少 4 页 × 7 = 28 张整页缩略图下载，
  //    远多于可见的 2 张；且页面自检应判定计数不变量失败。
  await t.test('对照模式：样例提前下载全部已读索引页缩略图（证明测试有判别力）', async () => {
    resetStats();
    const buggy = await runScenario(driver, srv.baseUrl, 'sample', 'buggy');
    const stats = getStats();
    const snap = buggy.snapshot;

    assert.deepEqual(snap.cards, [35, 36], '对照模式最终仍显示正确两张卡号');
    assert.equal(snap.eagerRows, 28, '对照模式应为 4 个索引页各渲染 7 个带图行');
    assert.ok(stats.thumbResponses >= 28, `服务端至少收到 28 张提前加载缩略图响应，实际 ${stats.thumbResponses}`);
    assert.ok(buggy.cdp.thumbResponses.length >= 28, 'CDP 应观察到至少 28 个缩略图响应');
    assert.ok(snap.report.thumbResourceCount > 2, '页面资源计时应显示远超可见数的缩略图');
    assert.equal(snap.report.invariant.thumbCountEqualsVisible, false, '对照模式必须被计数不变量判为失败');
    assert.match(snap.verdictClass, /fail/, '对照模式核验横幅应为 fail');

    console.log(`  ✓ buggy/sample: 最终卡号 [35,36]，实际缩略图响应 ${stats.thumbResponses}（CDP ${buggy.cdp.thumbResponses.length}），可见仅 2`);
  });
});
