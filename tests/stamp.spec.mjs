/*
 * 复写纸盖章 —— Playwright 真实浏览器规格测试。
 * 覆盖：公开样例（可信鼠标 + 可信键盘撤销/重做）、历史链、
 *       跨片段/折叠光标/单选片段/全选/空文档等边界、双面独立性、
 *       工具栏按钮、连续盖章、大文档性能、无外部请求。
 *
 * 运行：npm run test:playwright   （或 npx playwright test）
 * 可用 BASE_URL 指向已运行的静态服务。
 */
import { test, expect } from '@playwright/test';

const SAMPLE_HTML = '<em class="frag-italic">甲乙</em><strong class="frag-bold">丙丁</strong>';
const IS_MAC = process.platform === 'darwin';
const UNDO_KEY = IS_MAC ? 'Meta+Z' : 'Control+Z';
const REDO_KEY = IS_MAC ? 'Meta+Shift+Z' : 'Control+Shift+Z';

async function freshPage(page) {
  await page.goto('/');
  await page.waitForFunction(() => !!(window.CarbonCopy && document.getElementById('frontEditor')));
  await page.evaluate(() => window.CarbonCopy.resetSample());
}

async function pressUndo(page) {
  await page.keyboard.press(UNDO_KEY);
  await page.waitForTimeout(60);
}
async function pressRedo(page) {
  await page.keyboard.press(REDO_KEY);
  await page.waitForTimeout(60);
}

async function attachUndoCounters(page) {
  await page.evaluate(() => {
    window.__undoInputs = [];
    window.__redoInputs = [];
    const f = document.getElementById('frontEditor');
    f.addEventListener('beforeinput', (e) => {
      if (e.inputType === 'historyUndo') window.__undoInputs.push(e.inputType);
      if (e.inputType === 'historyRedo') window.__redoInputs.push(e.inputType);
    }, true);
  });
}

test.describe('复写纸双面盖章 · 题面公开样例', () => {
  test('乙丙跨斜体/粗体选区：盖章为甲盖章丁，一次原生撤销恢复，重做回位，背面不变', async ({ page }) => {
    const requests = [];
    page.on('request', (req) => requests.push(new URL(req.url())));
    await freshPage(page);
    await attachUndoCounters(page);

    const selected = await page.evaluate(() => window.CarbonCopy.selectSubstring('front', '乙丙'));
    expect(selected).toBe('乙丙');
    await expect(page.locator('#selectionReadout')).toHaveAttribute('data-crossing', 'true');

    // 真实鼠标点击（会经过 mousedown preventDefault 的选区保护路径）
    await page.locator('#stampBtn').click();

    await expect(page.locator('#frontEditor')).toHaveText('甲盖章丁');
    await expect(page.locator('#backEditor')).toHaveText('戊己');
    const stampCount = await page.locator('#frontEditor .stamp-mark').count();
    expect(stampCount).toBe(1);
    expect(await page.evaluate(() => window.CarbonCopy.getState().backHTML)).toBe('戊己');

    // 一次可信键盘原生撤销：整枚章（含跨片段替换）整体还原
    await pressUndo(page);
    await expect(page.locator('#frontEditor')).toHaveText('甲乙丙丁');
    expect(await page.evaluate(() => document.getElementById('frontEditor').innerHTML)).toBe(SAMPLE_HTML);
    expect(await page.evaluate(() => window.__undoInputs.length)).toBe(1);
    await expect(page.locator('#backEditor')).toHaveText('戊己');

    // 重做恢复到甲与丁之间的原位置
    await pressRedo(page);
    await expect(page.locator('#frontEditor')).toHaveText('甲盖章丁');
    expect(await page.evaluate(() => window.__redoInputs.length)).toBe(1);
    expect(await page.evaluate(() => window.CarbonCopy.getState().frontText.replace('盖章', ''))).toBe('甲丁');
    await expect(page.locator('#backEditor')).toHaveText('戊己');

    // 除 localhost 本地静态资源外没有任何外部请求
    const external = requests.filter((u) => !['127.0.0.1', 'localhost'].includes(u.hostname));
    expect(external.map((u) => u.hostname)).toEqual([]);
  });

  test('撤销盖章后，盖章之前键盘输入的正文仍可继续撤销', async ({ page }) => {
    await freshPage(page);
    // 真实键盘在文首输入一个正文字
    await page.evaluate(() => window.CarbonCopy.collapseAtCharacter('front', '甲', 'before'));
    await page.keyboard.type('序');
    await expect(page.locator('#frontEditor')).toHaveText('序甲乙丙丁');

    await page.evaluate(() => window.CarbonCopy.selectSubstring('front', '乙丙'));
    await page.locator('#stampBtn').click();
    await expect(page.locator('#frontEditor')).toHaveText('序甲盖章丁');

    await pressUndo(page); // 仅撤掉整枚章
    await expect(page.locator('#frontEditor')).toHaveText('序甲乙丙丁');
    await pressUndo(page); // 继续撤销此前输入
    await expect(page.locator('#frontEditor')).toHaveText('甲乙丙丁');
    expect(await page.evaluate(() => document.getElementById('frontEditor').innerHTML)).toBe(SAMPLE_HTML);
  });

  test('工具栏撤销/重做按钮与键盘原生栈一致', async ({ page }) => {
    await freshPage(page);
    await page.evaluate(() => window.CarbonCopy.selectSubstring('front', '乙丙'));
    await page.locator('#stampBtn').click();
    await expect(page.locator('#frontEditor')).toHaveText('甲盖章丁');
    await page.locator('#undoBtn').click();
    await expect(page.locator('#frontEditor')).toHaveText('甲乙丙丁');
    await page.locator('#redoBtn').click();
    await expect(page.locator('#frontEditor')).toHaveText('甲盖章丁');
  });
});

test.describe('边界条件', () => {
  const cases = [
    { name: '折叠光标在斜体片段内（甲|乙）', locate: ['collapse', '乙', 'before'], expected: '甲盖章乙丙丁' },
    { name: '折叠光标在斜体/粗体分界（丙之前）', locate: ['collapse', '丙', 'before'], expected: '甲乙盖章丙丁' },
    { name: '折叠光标在文末（丁之后）', locate: ['collapse', '丁', 'after'], expected: '甲乙丙丁盖章' },
    { name: '折叠光标在文首（甲之前）', locate: ['collapse', '甲', 'before'], expected: '盖章甲乙丙丁' }
  ];

  for (const c of cases) {
    test(c.name, async ({ page }) => {
      await freshPage(page);
      await page.evaluate((args) => {
        if (args[0] === 'collapse') window.CarbonCopy.collapseAtCharacter('front', args[1], args[2]);
      }, c.locate);
      await page.locator('#stampBtn').click();
      await expect(page.locator('#frontEditor')).toHaveText(c.expected);
      await pressUndo(page);
      expect(await page.evaluate(() => document.getElementById('frontEditor').innerHTML)).toBe(SAMPLE_HTML);
    });
  }

  test('选区完整覆盖单个斜体片段「甲乙」时整段替换且一步还原', async ({ page }) => {
    await freshPage(page);
    expect(await page.evaluate(() => window.CarbonCopy.selectSubstring('front', '甲乙'))).toBe('甲乙');
    await page.locator('#stampBtn').click();
    await expect(page.locator('#frontEditor')).toHaveText('盖章丙丁');
    await pressUndo(page);
    expect(await page.evaluate(() => document.getElementById('frontEditor').innerHTML)).toBe(SAMPLE_HTML);
  });

  test('全选正面后盖章只留章，一次撤销完整恢复', async ({ page }) => {
    await freshPage(page);
    await page.evaluate(() => window.CarbonCopy.selectAll('front'));
    await page.locator('#stampBtn').click();
    await expect(page.locator('#frontEditor')).toHaveText('盖章');
    await pressUndo(page);
    expect(await page.evaluate(() => document.getElementById('frontEditor').innerHTML)).toBe(SAMPLE_HTML);
  });

  test('空文档盖章：第一次撤销只撤章，第二次撤销恢复被删正文', async ({ page }) => {
    await freshPage(page);
    await page.evaluate(() => window.CarbonCopy.selectAll('front'));
    await page.keyboard.press('Backspace');
    await expect(page.locator('#frontEditor')).toHaveText('');
    await page.locator('#stampBtn').click();
    await expect(page.locator('#frontEditor')).toHaveText('盖章');
    await pressUndo(page);
    await expect(page.locator('#frontEditor')).toHaveText('');
    await pressUndo(page);
    await expect(page.locator('#frontEditor')).toHaveText('甲乙丙丁');
    expect(await page.evaluate(() => document.getElementById('frontEditor').innerHTML)).toBe(SAMPLE_HTML);
  });

  test('背面独立编辑后，正面完整盖章/撤销/重做周期不影响背面', async ({ page }) => {
    await freshPage(page);
    await page.evaluate(() => window.CarbonCopy.collapseAtCharacter('back', '己', 'after'));
    await page.keyboard.type('庚');
    await expect(page.locator('#backEditor')).toHaveText('戊己庚');

    await page.evaluate(() => window.CarbonCopy.selectSubstring('front', '乙丙'));
    await page.locator('#stampBtn').click();
    await expect(page.locator('#backEditor')).toHaveText('戊己庚');
    await pressUndo(page);
    await expect(page.locator('#backEditor')).toHaveText('戊己庚');
    await pressRedo(page);
    await expect(page.locator('#backEditor')).toHaveText('戊己庚');
    await expect(page.locator('#frontEditor')).toHaveText('甲盖章丁');
  });

  test('连续两次盖章各占一个撤销步', async ({ page }) => {
    await freshPage(page);
    await page.evaluate(() => window.CarbonCopy.selectSubstring('front', '乙丙'));
    await page.locator('#stampBtn').click();
    await expect(page.locator('#frontEditor')).toHaveText('甲盖章丁');
    await page.evaluate(() => window.CarbonCopy.collapseAtCharacter('front', '丁', 'after'));
    await page.locator('#stampBtn').click();
    await expect(page.locator('#frontEditor')).toHaveText('甲盖章丁盖章');
    await pressUndo(page);
    await expect(page.locator('#frontEditor')).toHaveText('甲盖章丁');
    await pressUndo(page);
    await expect(page.locator('#frontEditor')).toHaveText('甲乙丙丁');
  });
});

test.describe('性能与测试页', () => {
  test('约 4000 字 / 2000 个内联片段的大文档：跨边界盖章与一次撤销快速且完整', async ({ page }) => {
    await freshPage(page);
    const info = await page.evaluate(() => window.CarbonCopy.loadLargeDocument(1000));
    expect(info.textLength).toBeGreaterThanOrEqual(4000);
    const beforeHTML = await page.evaluate(() => window.CarbonCopy.getState().frontHTML);

    const selected = await page.evaluate(() => window.CarbonCopy.selectSubstring('front', '乙丙'));
    expect(selected).toBe('乙丙');

    const stamp = await page.evaluate(() => window.CarbonCopy.stamp());
    expect(stamp.ok).toBe(true);
    expect(stamp.ms).toBeLessThan(500);
    const state = await page.evaluate(() => window.CarbonCopy.getState());
    expect(state.frontText.startsWith('甲盖章丁')).toBe(true);
    expect(state.frontLength).toBe(info.textLength);

    const undoStart = Date.now();
    await pressUndo(page);
    const undoWallMs = Date.now() - undoStart;
    expect(undoWallMs).toBeLessThan(2000);
    expect(await page.evaluate(() => window.CarbonCopy.getState().frontHTML)).toBe(beforeHTML);

    // 输出实测数据，便于核验记录
    console.log(`[perf] fragments=${info.inlineFragments} chars=${info.textLength} stampCmd=${stamp.ms.toFixed(2)}ms undoKeyWall=${undoWallMs}ms`);
  });

  test('tests/browser-tests.html 内嵌全套件在 Chromium 中全部通过', async ({ page }) => {
    await page.goto('/tests/browser-tests.html');
    await page.waitForFunction(() => window.__BROWSER_TEST_DONE__ === true, null, { timeout: 120_000 });
    const report = await page.evaluate(() => window.__BROWSER_TEST_REPORT__);
    expect(report.failed, JSON.stringify(report.results.filter((r) => !r.ok), null, 2)).toBe(0);
    expect(report.passed).toBeGreaterThanOrEqual(16);
  });
});
