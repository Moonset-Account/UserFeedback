/**
 * index-smoke.test.mjs — 对真实浏览器入口 index.html 的端到端冒烟：
 * 通过 CDP 打开 http://127.0.0.1:<ephemeral>/ ，等待自动挂载的 window.__DRAG_LAB__，
 * 点击页面上真实的“复现题面”按钮（走 index.html 自身的 bootstrap 与默认 rAF 节奏），
 * 核对 96 记录 / 3 次合并写入 / 96 次旧直写 / 32 个有序经过 / 通过裁决，再验证重置按钮。
 *
 * 单独运行：node --test test/index-smoke.test.mjs
 */

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { startChromePage, waitForPageValue, CHROME_PATH } from '../scripts/browser-check.mjs';

test('index.html 入口：真实点击复现题面按钮，3 vs 96 与序列完整', { timeout: 180_000 }, async () => {
  if (!CHROME_PATH) {
    console.log('跳过 index 冒烟：未找到 Chrome/Chromium（设置 CHROME_PATH 可指定）。');
    return;
  }

  const page = await startChromePage({ pathname: '/' });
  try {
    // 1) 入口自动挂载完成。
    const labReady = await waitForPageValue(
      page,
      'Boolean(window.__DRAG_LAB__) && document.querySelectorAll(".target").length === 32',
      { timeoutMs: 20_000 },
    );
    assert.ok(labReady, 'index.html 应自动挂载实验台并渲染 32 个目标');

    const initial = await page.evaluate(`(() => ({
      title: document.title,
      h1: document.querySelector('h1')?.textContent?.trim(),
      buttons: document.querySelectorAll('button[data-action]').length,
      entryModule: !!document.querySelector('script[src="./src/app.js"]'),
    }))()`);
    assert.match(initial.title, /32/);
    assert.match(initial.h1, /32 个高度不同的目标/);
    assert.ok(initial.buttons >= 9, `场景+重置按钮数量应≥9，实际 ${initial.buttons}`);
    assert.equal(initial.entryModule, true);

    // 2) 点击真实主按钮（事件委托在 root 上，.click() 产生真实 click 事件冒泡）。
    const clicked = await page.evaluate(`(() => {
      const btn = document.querySelector('button[data-action="canonical"]');
      if (!btn) return false;
      btn.click();
      return true;
    })()`);
    assert.equal(clicked, true);

    // 3) 等待控制器产出报告（默认 pacing 260ms × 2 个窗口间隔 + 真实 rAF）。
    const reportReady = await waitForPageValue(
      page,
      'window.__DRAG_LAB__ && window.__DRAG_LAB__.report ? true : false',
      { timeoutMs: 45_000 },
    );
    assert.ok(reportReady, '题面场景应在超时内完成并产出报告');

    const snapshot = await page.evaluate(`(() => {
      const lab = window.__DRAG_LAB__;
      const r = lab.report;
      return JSON.stringify({
        state: lab.state,
        reportOk: r ? r.ok : null,
        failedChecks: r && !r.ok ? r.checks.filter(c => !c.ok).map(c => c.name + ' :: ' + c.detail) : [],
        verdict: document.querySelector('[data-testid="verdict"]')?.textContent ?? '',
        chips: document.querySelectorAll('.seq-chip').length,
        passedTargets: document.querySelectorAll('.target.is-passed').length,
        pins: document.querySelectorAll('.landing-pin').length,
        mainDomWrites: lab.view.domMainWrites,
        ghostDomWrites: lab.view.domGhostWrites,
        writesText: document.querySelector('[data-testid="stat-writes"]')?.textContent,
        naiveText: document.querySelector('[data-testid="stat-naive"]')?.textContent,
        recordsText: document.querySelector('[data-testid="stat-records"]')?.textContent,
        hitText: document.querySelector('[data-testid="stat-hit"]')?.textContent,
      });
    })()`);
    const snap = JSON.parse(snapshot);

    assert.equal(snap.reportOk, true, `场景裁决应通过；失败项：${JSON.stringify(snap.failedChecks, null, 2)}`);
    assert.equal(snap.recordsText, '96');
    assert.equal(snap.writesText, '3', '三个刷新窗口合并写入必须为 3');
    assert.equal(snap.naiveText, '96', '旧实现逐记录直写必须为 96');
    assert.equal(snap.state.fixedWrites, 3);
    assert.equal(snap.state.naiveWrites, 96);
    assert.equal(snap.state.records, 96);
    assert.equal(snap.state.frames, 3);
    assert.equal(snap.state.passes.length, 32);
    assert.deepEqual(snap.state.passes[0], 'T01');
    assert.deepEqual(snap.state.passes[31], 'T32');
    assert.equal(snap.chips, 32);
    assert.equal(snap.passedTargets, 32);
    assert.equal(snap.pins, 3, '三个窗口各一个最终落点图钉');
    assert.equal(snap.mainDomWrites, 3, '真实 style.transform 赋值计数=3');
    assert.equal(snap.ghostDomWrites, 96, '幽灵标记真实直写计数=96');
    assert.match(snap.verdict, /✓ 通过/);
    assert.match(snap.hitText, /无命中/, '主场景最后落点在底部无命中区');

    // 4) 重置按钮清空计数与序列。
    await page.evaluate(`document.querySelector('button[data-action="reset"]').click()`);
    await new Promise((resolve) => setTimeout(resolve, 300));
    const afterReset = await page.evaluate(`(() => JSON.stringify({
      writes: window.__DRAG_LAB__.state.fixedWrites,
      naive: window.__DRAG_LAB__.state.naiveWrites,
      chips: document.querySelectorAll('.seq-chip').length,
      verdict: document.querySelector('[data-testid="verdict"]').textContent,
      mainDomWrites: window.__DRAG_LAB__.view.domMainWrites,
    }))()`);
    const reset = JSON.parse(afterReset);
    assert.equal(reset.writes, 0);
    assert.equal(reset.naive, 0);
    assert.equal(reset.chips, 0);
    assert.equal(reset.mainDomWrites, 0);
    assert.match(reset.verdict, /已重置/);

    // 5) 页面无未捕获异常。
    const exceptions = page.exceptions().map(
      (ex) => ex.exceptionDetails?.exception?.description ?? ex.text ?? String(ex),
    );
    assert.deepEqual(exceptions, [], `index.html 不应有未捕获异常：${exceptions.join('\n')}`);
  } finally {
    await page.cleanup();
  }
});
