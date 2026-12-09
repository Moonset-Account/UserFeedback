/* ============================================================
 * Playwright 规格（可选通道）——契约与 tests/browser-check.mjs 一致。
 * 运行前提：环境中已存在 @playwright/test（无需联网安装），
 *   npm run test:pw
 * 若 Playwright 不可用，请使用零依赖主通道：npm test
 * ============================================================ */
const { test, expect } = require('@playwright/test');

const PALETTE = {
  base: { text: '#1e40af', edge: '#0d9488' },
  mark: { text: '#b45309', edge: '#7e22ce' },
  warning: { text: '#dc2626', edge: '#15803d' },
};
const TEXT_ORDER = ['warning', 'mark', 'base'];
const EDGE_ORDER = ['base', 'mark', 'warning'];

function rgb(hex) {
  const n = Number.parseInt(hex.slice(1), 16);
  return `rgb(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255})`;
}

function expectedRows(n, loaded) {
  const tw = TEXT_ORDER.find((g) => loaded.includes(g));
  const ew = EDGE_ORDER.find((g) => loaded.includes(g));
  return Array.from({ length: n }, (_, k) => {
    const i = k + 1;
    const even = i % 2 === 0;
    return {
      index: i,
      text: rgb(PALETTE[tw].text),
      edge: even ? rgb(PALETTE[ew].edge) : rgb(PALETTE[tw].text),
    };
  });
}

async function readRows(page) {
  return page.evaluate(() => window.ProofLab.readAll());
}

async function expectTable(page, n, loaded, label) {
  const rows = await readRows(page);
  expect(rows, `[${label}] 张数`).toHaveLength(n);
  const expected = expectedRows(n, loaded);
  const problems = [];
  for (const e of expected) {
    const r = rows.find((x) => x.index === e.index);
    if (!r) {
      problems.push(`#${e.index} missing`);
      continue;
    }
    if (r.text !== e.text) problems.push(`#${e.index} text ${r.text} != ${e.text}`);
    if (r.edge !== e.edge) problems.push(`#${e.index} edge ${r.edge} != ${e.edge}`);
    expect(r.forced, `#${e.index} forced marker`).toBe(e.index % 2 === 0);
  }
  expect(problems, `[${label}] 颜色约定`).toEqual([]);
}

async function collectCssRequests(page) {
  const css = [];
  const archive = [];
  page.on('request', (req) => {
    const u = req.url();
    if (/\.css(\?|$)/i.test(u)) css.push(u.split('/').pop());
    if (/archive/i.test(u)) archive.push(u);
  });
  return { css, archive };
}

test.describe('校样页颜色级联契约', () => {
  test('冷页面 n=24 边界：仅基础样式；逐张两色正确；archive 零请求', async ({ page, baseURL }) => {
    const net = await collectCssRequests(page);
    await page.goto(`${baseURL}/index.html?n=24`, { waitUntil: 'load' });
    await page.evaluate(() => window.ProofLab.ready);
    await expect(page.locator('.proof')).toHaveCount(24);
    await expectTable(page, 24, ['base'], 'cold-24');
    expect(net.css.sort()).toEqual(['base.css']);
    expect(net.archive).toEqual([]);
    await expect(page.locator('#open-archive')).toBeDisabled();
    expect(await page.locator('link[href*="archive"]').count()).toBe(0);
  });

  test('冷页面 n=37 上界：37 张全部符合且读取性能合理', async ({ page, baseURL }) => {
    await page.goto(`${baseURL}/index.html?n=37`, { waitUntil: 'load' });
    await page.evaluate(() => window.ProofLab.ready);
    await expect(page.locator('.proof')).toHaveCount(37);
    await expectTable(page, 37, ['base'], 'cold-37');
    const perf = await page.evaluate(() => {
      const t0 = performance.now();
      window.ProofLab.readAll();
      return { mountMs: window.ProofLab.state.mountMs, readMs: performance.now() - t0 };
    });
    expect(perf.mountMs).toBeLessThan(1000);
    expect(perf.readMs).toBeLessThan(500);
  });

  test('真实点击：标记先到、警示后到，每阶段颜色正确且网络仅 3 份 CSS', async ({ page, baseURL }) => {
    const net = await collectCssRequests(page);
    await page.goto(`${baseURL}/index.html?n=30`, { waitUntil: 'load' });
    await page.evaluate(() => window.ProofLab.ready);

    await page.click('#open-mark');
    await page.waitForFunction(() => window.ProofLab.state.snapshotCount >= 2);
    await expectTable(page, 30, ['base', 'mark'], 'mark-first-stage');
    await expect(page.locator('#open-mark')).toBeDisabled();

    await page.click('#open-warning');
    await page.waitForFunction(() => window.ProofLab.state.snapshotCount >= 3);
    await expectTable(page, 30, ['base', 'mark', 'warning'], 'both-final');
    expect(net.css.sort()).toEqual(['base.css', 'mark.css', 'warning.css']);
    expect(net.archive).toEqual([]);
    await expect(page.locator('#verify-summary')).toContainText('✓');
  });

  test('API 顺序：警示先到、标记后到，后到弱规则不导致倒退（含历史快照）', async ({ page, baseURL }) => {
    await page.goto(`${baseURL}/index.html?n=27`, { waitUntil: 'load' });
    await page.evaluate(() => window.ProofLab.ready);

    await page.evaluate(() => window.ProofLab.openGroup('warning'));
    await expectTable(page, 27, ['base', 'warning'], 'warning-first');

    await page.evaluate(() => window.ProofLab.openGroup('mark'));
    await expectTable(page, 27, ['base', 'warning', 'mark'], 'mark-late-no-regression');

    const snaps = await page.evaluate(() => window.ProofLab.snapshots());
    expect(snaps).toHaveLength(3);
    const stages = { 0: ['base'], 1: ['base', 'warning'], 2: ['base', 'warning', 'mark'] };
    for (const s of snaps) {
      const expected = expectedRows(27, stages[s.seq]);
      for (const e of expected) {
        const r = s.rows.find((x) => x.index === e.index);
        expect(r.text).toBe(e.text);
        expect(r.edge).toBe(e.edge);
      }
      expect(s.pass).toBe(27);
    }
  });

  test('网络竞态：强制 warning 响应先于 mark，任意到达顺序下中间与最终态均正确', async ({ page, baseURL }) => {
    await page.route('**/styles/mark.css*', async (route) => {
      await new Promise((r) => setTimeout(r, 700));
      await route.continue();
    });
    await page.goto(`${baseURL}/index.html?n=25`, { waitUntil: 'load' });
    await page.evaluate(() => window.ProofLab.ready);

    await page.evaluate(() =>
      Promise.all([window.ProofLab.openGroup('mark'), window.ProofLab.openGroup('warning')]),
    );
    const order = await page.evaluate(() =>
      window.ProofLab.snapshots().filter((s) => s.seq >= 1).map((s) => s.arrived),
    );
    expect(order[0]).toBe('warning');
    await expectTable(page, 25, ['base', 'mark', 'warning'], 'race-final');

    const first = await page.evaluate(() => window.ProofLab.snapshots().find((s) => s.arrived === 'warning'));
    const expectedFirst = expectedRows(25, ['base', 'warning']);
    for (const e of expectedFirst) {
      const r = first.rows.find((x) => x.index === e.index);
      expect(r.text).toBe(e.text);
      expect(r.edge).toBe(e.edge);
    }
  });

  test('无 n 冷页：随机张数落在 24–37 且全表符合', async ({ page, baseURL }) => {
    await page.goto(`${baseURL}/index.html`, { waitUntil: 'load' });
    await page.evaluate(() => window.ProofLab.ready);
    const n = await page.evaluate(() => window.ProofLab.count);
    expect(n).toBeGreaterThanOrEqual(24);
    expect(n).toBeLessThanOrEqual(37);
    await expectTable(page, n, ['base'], 'random-cold');
  });
});
