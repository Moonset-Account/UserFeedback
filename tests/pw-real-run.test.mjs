/*
 * 用本机已存在的 Playwright 1.62.1（codex 运行时依赖，非联网安装）+ 系统 Chrome
 * 对本题应用做权威的真实输入核验。通过 node:test 执行：
 *   node --test tests/pw-real-run.test.mjs
 * 结果写入 tests/results/pw-real-run.json。
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createServer } from '../scripts/serve.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const RESULTS_DIR = path.join(__dirname, 'results');
const PORT = Number(process.env.PW_PORT || 8132);
const BASE = `http://127.0.0.1:${PORT}`;

const require = createRequire(import.meta.url);
const CODEX_PW = path.join(process.env.HOME || '', '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const PW_DIR = process.env.PLAYWRIGHT_DIR || (fs.existsSync(CODEX_PW) ? CODEX_PW : 'playwright');
let chromium = null;
try {
  ({ chromium } = require(PW_DIR));
} catch {
  try { ({ chromium } = require(path.join(PW_DIR, 'index.js'))); } catch { chromium = null; }
}
const CHROME_CANDIDATES = [
  process.env.CHROME_BIN,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium'
].filter(Boolean);
const CHROME = CHROME_CANDIDATES.find((p) => { try { return fs.existsSync(p); } catch { return false; } }) || null;

const SAMPLE_HTML = '<em class="frag-italic">甲乙</em><strong class="frag-bold">丙丁</strong>';

test('Playwright 真实鼠标/键盘核验复写纸盖章撤销', async (t) => {
  if (!chromium) { t.skip('未找到本地 Playwright 模块（可设置 PLAYWRIGHT_DIR，或使用 npm run test:playwright / node tests/run-cdp.mjs）'); return; }
  if (!CHROME) { t.skip('未找到系统 Chrome/Chromium（可设置 CHROME_BIN）'); return; }
  fs.mkdirSync(RESULTS_DIR, { recursive: true });
  const server = createServer();
  await new Promise((resolve) => server.listen(PORT, '127.0.0.1', resolve));

  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  const consoleErrors = [];
  const pageErrors = [];
  page.on('console', (msg) => { if (msg.type() === 'error') consoleErrors.push(msg.text()); });
  page.on('pageerror', (err) => pageErrors.push(String(err && err.message || err)));

  const record = { at: new Date().toISOString(), playwright: '1.62.1(local-cache)', browser: CHROME, checks: [], chords: {} };
  const check = (name, cond, detail) => {
    record.checks.push({ name, ok: !!cond, detail: detail || '' });
    assert.ok(cond, name + (detail ? ' — ' + detail : ''));
  };

  try {
    await page.goto(BASE + '/', { waitUntil: 'load' });
    await page.waitForFunction(() => !!(window.CarbonCopy && document.getElementById('frontEditor')));
    await page.evaluate(() => {
      window.__undoInputs = [];
      window.__redoInputs = [];
      document.getElementById('frontEditor').addEventListener('beforeinput', (e) => {
        if (e.inputType === 'historyUndo') window.__undoInputs.push(e.inputType);
        if (e.inputType === 'historyRedo') window.__redoInputs.push(e.inputType);
      }, true);
    });
    await page.evaluate(() => window.CarbonCopy.resetSample());
    await page.evaluate(() => window.CarbonCopy.selectSubstring('front', '乙丙'));
    check('跨片段选区就绪', await page.evaluate(() => document.getElementById('selectionReadout').dataset.crossing) === 'true');

    await page.locator('#stampBtn').click();
    check('真实点击盖章 → 甲盖章丁', (await page.locator('#frontEditor').textContent()) === '甲盖章丁');
    check('背面不变', (await page.locator('#backEditor').textContent()) === '戊己');

    // 依次尝试 Ctrl+Z 与 Meta+Z，记录在本机无头 Chrome 下哪条和弦被原生撤销识别
    let undoChord = null;
    for (const chord of ['Control+Z', 'Meta+Z']) {
      await page.keyboard.press(chord);
      await page.waitForTimeout(120);
      if ((await page.locator('#frontEditor').textContent()) === '甲乙丙丁') { undoChord = chord; break; }
      // 若该和弦触发了别的状态，重新盖章再试下一种
      await page.evaluate(() => { window.CarbonCopy.resetSample(); window.CarbonCopy.selectSubstring('front', '乙丙'); });
      await page.locator('#stampBtn').click();
      await page.waitForTimeout(80);
    }
    record.chords.undo = undoChord;
    check('一次真实键盘撤销恢复甲乙丙丁', undoChord !== null, 'working=' + undoChord);
    check('撤销后 HTML 结构严格还原',
      (await page.evaluate(() => document.getElementById('frontEditor').innerHTML)) === SAMPLE_HTML);
    check('真实键盘撤销产生恰好一次 historyUndo 事件',
      (await page.evaluate(() => window.__undoInputs.length)) === 1,
      'count=' + await page.evaluate(() => window.__undoInputs.length));
    check('撤销后背面仍为戊己', (await page.locator('#backEditor').textContent()) === '戊己');

    let redoChord = null;
    for (const chord of ['Control+Shift+Z', 'Meta+Shift+Z', 'Meta+Y']) {
      await page.keyboard.press(chord);
      await page.waitForTimeout(120);
      if ((await page.locator('#frontEditor').textContent()) === '甲盖章丁') { redoChord = chord; break; }
    }
    record.chords.redo = redoChord;
    check('真实键盘重做恢复甲盖章丁', redoChord !== null, 'working=' + redoChord);
    check('真实键盘重做产生恰好一次 historyRedo 事件',
      (await page.evaluate(() => window.__redoInputs.length)) === 1,
      'count=' + await page.evaluate(() => window.__redoInputs.length));

    // 历史链：真实键盘输入前置正文
    await page.evaluate(() => window.CarbonCopy.resetSample());
    await page.evaluate(() => window.CarbonCopy.collapseAtCharacter('front', '甲', 'before'));
    await page.keyboard.type('序');
    check('键盘输入前置正文', (await page.locator('#frontEditor').textContent()) === '序甲乙丙丁');
    await page.evaluate(() => window.CarbonCopy.selectSubstring('front', '乙丙'));
    await page.locator('#stampBtn').click();
    check('盖章后含前置正文', (await page.locator('#frontEditor').textContent()) === '序甲盖章丁');
    await page.keyboard.press(undoChord || 'Control+Z');
    await page.waitForTimeout(80);
    check('第一次撤销只撤章', (await page.locator('#frontEditor').textContent()) === '序甲乙丙丁');
    await page.keyboard.press(undoChord || 'Control+Z');
    await page.waitForTimeout(80);
    check('第二次撤销继续撤掉前置正文', (await page.locator('#frontEditor').textContent()) === '甲乙丙丁');

    // 跑浏览器内 16 用例测试页（同一 Playwright/Chrome）
    await page.goto(BASE + '/tests/browser-tests.html', { waitUntil: 'load' });
    await page.waitForFunction(() => window.__BROWSER_TEST_DONE__ === true, null, { timeout: 120000 });
    const report = await page.evaluate(() => window.__BROWSER_TEST_REPORT__);
    record.browserSuite = { total: report.total, passed: report.passed, failed: report.failed, perf: report.perf };
    check('浏览器测试页 16/16 通过', report.failed === 0 && report.passed === 16,
      JSON.stringify(report.results.filter((r) => !r.ok)));

    record.consoleErrors = consoleErrors;
    record.pageErrors = pageErrors;
    check('无页面 JS 错误', pageErrors.length === 0, pageErrors.join(' | '));
  } finally {
    record.ok = record.checks.every((c) => c.ok);
    fs.writeFileSync(path.join(RESULTS_DIR, 'pw-real-run.json'), JSON.stringify(record, null, 2), 'utf8');
    console.log('PW_REAL_RUN', JSON.stringify({ ok: record.ok, chords: record.chords, suite: record.browserSuite, pageErrors: record.pageErrors }, null, 2));
    await browser.close().catch(() => {});
    await new Promise((resolve) => server.close(resolve));
  }
});
