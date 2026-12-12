/* ============================================================
 * Playwright 版核验（可选）：npm run test:pw
 * 主核验套件是零依赖的 tests/verify.mjs（npm test）。
 * 两套用例断言同一组题面验收点。
 * ============================================================ */
import { test, expect } from '@playwright/test';

const RED = 'cover-red-vertical-20x32.svg';
const GREEN = 'cover-green-horizontal-80x20.svg';
const RED_BYTES = 4096;
const GREEN_BYTES = 12288;
const BUDGET = 16 * 1024;

const SAMPLER = `(() => {
  window.__frames = [];
  const tick = () => {
    const t = document.getElementById('articleTitle');
    const im = document.getElementById('coverImg');
    if (t) window.__frames.push({ top: t.getBoundingClientRect().top, complete: !!(im && im.complete), nw: im ? im.naturalWidth : 0 });
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
})();`;

async function attachCoverAudit(page) {
  const events = [];
  const bodies = new Map();
  page.on('response', async (resp) => {
    const url = resp.url();
    if (!url.includes('/assets/cover-')) return;
    let bytes = null;
    try { bytes = (await resp.body()).length; } catch { bytes = null; }
    events.push({ url, status: resp.status(), bytes, mime: resp.headers()['content-type'] || '' });
    if (resp.status() === 200 && bytes != null && !bodies.has(url.split('?')[0])) {
      bodies.set(url.split('?')[0], bytes);
    }
  });
  page.on('console', (msg) => { if (msg.type() === 'error') events.push({ consoleError: msg.text() }); });
  page.on('pageerror', (err) => events.push({ pageError: String(err) }));
  return { events, bodies };
}

async function coverPixels(page) {
  return page.evaluate(async () => {
    const img = document.getElementById('coverImg');
    await img.decode().catch(() => {});
    const c = document.createElement('canvas');
    c.width = img.naturalWidth; c.height = img.naturalHeight;
    const ctx = c.getContext('2d');
    ctx.drawImage(img, 0, 0);
    const d = ctx.getImageData(0, 0, c.width, c.height).data;
    let r = 0, g = 0, b = 0, n = 0;
    for (let i = 0; i < d.length; i += 4) { r += d[i]; g += d[i + 1]; b += d[i + 2]; n++; }
    const rect = img.getBoundingClientRect();
    return { natural: [img.naturalWidth, img.naturalHeight], avg: [r / n, g / n, b / n], rect: { w: rect.width, h: rect.height } };
  });
}

function expectRed(p) {
  expect(p.natural).toEqual([20, 32]);
  expect(p.avg[0]).toBeGreaterThan(130);
  expect(p.avg[0]).toBeGreaterThan(p.avg[1] * 1.7);
  expect(p.avg[0]).toBeGreaterThan(p.avg[2] * 1.7);
}
function expectGreen(p) {
  expect(p.natural).toEqual([80, 20]);
  expect(p.avg[1]).toBeGreaterThan(110);
  expect(p.avg[1]).toBeGreaterThan(p.avg[0] * 1.5);
  expect(p.avg[1]).toBeGreaterThan(p.avg[2] * 1.12);
}

test.describe('报刊阅读窗容器宽度艺术指导', () => {
  test('冷开 240：仅 4KiB 红签、标题解码位移≤1px', async ({ page }) => {
    await page.addInitScript(SAMPLER);
    const audit = await attachCoverAudit(page);
    await page.goto('/?w=240', { waitUntil: 'load' });

    await expect.poll(async () => page.evaluate(() => {
      const i = document.getElementById('coverImg');
      return i.complete && i.naturalWidth === 20;
    }), { timeout: 10000 }).toBeTruthy();
    await page.waitForTimeout(300);

    const state = await page.evaluate(() => window.readingWindow.getState());
    expect(state.variant).toBe('narrow');
    expect(Math.abs(state.containerWidth - 240)).toBeLessThan(0.6);

    const pixels = await coverPixels(page);
    expectRed(pixels);
    expect(Math.abs(pixels.rect.w - 240)).toBeLessThan(1.2);
    expect(Math.abs(pixels.rect.h - 384)).toBeLessThan(1.6);

    const metric = await page.evaluate(() => {
      const f = window.__frames.filter((x) => x.top != null);
      const tops = f.map((x) => x.top);
      return { spread: Math.max(...tops) - Math.min(...tops), count: f.length };
    });
    expect(metric.count).toBeGreaterThan(2);
    expect(metric.spread).toBeLessThanOrEqual(1);

    const coverResponses = audit.events.filter((e) => e.url);
    expect(coverResponses).toHaveLength(1);
    expect(coverResponses[0].url).toContain(RED);
    expect(coverResponses[0].status).toBe(200);
    expect(coverResponses[0].bytes).toBe(RED_BYTES);
    expect(coverResponses[0].mime).toContain('svg');
    expect([...audit.bodies.values()].reduce((a, b) => a + b, 0)).toBe(RED_BYTES);
    expect(audit.events.filter((e) => e.pageError || e.consoleError)).toEqual([]);

    await page.screenshot({ path: 'tests/artifacts/pw-cold-240.png', clip: await page.locator('#readingWindow').boundingBox() });
  });

  test('样例流程 280→380→折回 280：绿签比例正确、红签恢复、合计≤16KiB', async ({ page }) => {
    const audit = await attachCoverAudit(page);
    await page.goto('/?w=280', { waitUntil: 'load' });
    await expect.poll(() => page.evaluate(() => {
      const i = document.getElementById('coverImg'); return i.complete && i.naturalWidth === 20;
    })).toBeTruthy();
    expectRed(await coverPixels(page));

    await page.locator('.width-btn[data-width="380"]').click();
    await expect.poll(() => page.evaluate(() => window.readingWindow.getState().variant)).toBe('wide');
    await expect.poll(() => page.evaluate(() => document.getElementById('coverImg').naturalWidth)).toBe(80);
    await page.waitForTimeout(200);
    let green = await coverPixels(page);
    expectGreen(green);
    expect(Math.abs(green.rect.w - 380)).toBeLessThan(1.2);
    expect(Math.abs(green.rect.h - 95)).toBeLessThan(1.6);
    await expect(page.locator('#variantBadge')).toHaveText(/绿签\s*80×20/);
    await page.screenshot({ path: 'tests/artifacts/pw-wide-380.png', clip: await page.locator('#readingWindow').boundingBox() });

    await page.locator('#foldBack').click();
    await expect.poll(() => page.evaluate(() => window.readingWindow.getState().variant)).toBe('narrow');
    await expect.poll(() => page.evaluate(() => document.getElementById('coverImg').naturalWidth)).toBe(20);
    await page.waitForTimeout(200);
    const redAgain = await coverPixels(page);
    expectRed(redAgain);
    expect(Math.abs(redAgain.rect.w - 280)).toBeLessThan(1.2);
    expect(Math.abs(redAgain.rect.h - 448)).toBeLessThan(1.6);
    await expect(page.locator('#variantBadge')).toHaveText(/红签\s*20×32/);
    await page.screenshot({ path: 'tests/artifacts/pw-fold-280.png', clip: await page.locator('#readingWindow').boundingBox() });

    const totalUnique = [...audit.bodies.values()].reduce((a, b) => a + b, 0);
    expect(totalUnique).toBe(RED_BYTES + GREEN_BYTES);
    expect(totalUnique).toBeLessThanOrEqual(BUDGET);
    const red200 = audit.events.filter((e) => e.url && e.url.includes(RED) && e.status === 200);
    expect(red200.length).toBeLessThanOrEqual(1);
    expect(audit.events.filter((e) => e.pageError || e.consoleError)).toEqual([]);
  });

  test('边界 299/300/301 与拖拽、键盘、按钮交互', async ({ page }) => {
    await page.goto('/?w=280', { waitUntil: 'load' });
    await expect.poll(() => page.evaluate(() => document.getElementById('coverImg').naturalWidth)).toBe(20);

    await page.evaluate(() => window.readingWindow.setWidth(299));
    await expect.poll(() => page.evaluate(() => window.readingWindow.getState().variant)).toBe('narrow');

    await page.evaluate(() => window.readingWindow.setWidth(300));
    await expect.poll(() => page.evaluate(() => window.readingWindow.getState().variant)).toBe('wide');
    await expect.poll(() => page.evaluate(() => document.getElementById('coverImg').naturalWidth)).toBe(80);
    const at300 = await coverPixels(page);
    expect(Math.abs(at300.rect.h - 75)).toBeLessThan(1.6);

    await page.evaluate(() => window.readingWindow.setWidth(301));
    await page.waitForTimeout(120);
    expect(await page.evaluate(() => window.readingWindow.getState().variant)).toBe('wide');

    await page.locator('#widthRange').focus();
    await page.keyboard.press('ArrowLeft');
    await page.keyboard.press('ArrowLeft');
    await expect.poll(() => page.evaluate(() => window.readingWindow.getState().variant)).toBe('narrow');
    expect(await page.locator('#widthRange').inputValue()).toBe('299');

    const handle = page.locator('#resizeHandle');
    const box = await handle.boundingBox();
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width / 2 + 40, box.y + box.height / 2, { steps: 12 });
    await page.mouse.up();
    await expect.poll(() => page.evaluate(() => window.readingWindow.getState().variant)).toBe('wide');

    await page.locator('.width-btn[data-width="240"]').click();
    await expect.poll(() => page.evaluate(() => window.readingWindow.getState().variant)).toBe('narrow');
    await page.locator('.width-btn[data-width="340"]').click();
    await expect.poll(() => page.evaluate(() => document.getElementById('coverImg').naturalWidth)).toBe(80);
    await page.locator('#foldBack').click();
    await expect.poll(() => page.evaluate(() => window.readingWindow.getState().containerWidth)).toBe(280);
  });
});
