// 边界条件：祖先否决、直接打开内页、非法参数、无外部请求。
import test from 'node:test';
import assert from 'node:assert/strict';
import { startServer } from '../server.mjs';
import { Browser, delay, findChrome } from './helpers/chrome.mjs';

const SKIP = findChrome()
  ? false
  : '未找到本机 Chrome/Chromium；可通过 CHROME_PATH 指定后重跑 tests/edge.test.mjs';

async function leafInfo(page, frame) {
  return page.evaluate(
    frame.id,
    `({
      fullscreenEnabled: document.fullscreenEnabled,
      allowsFeature: (document.featurePolicy && typeof document.featurePolicy.allowsFeature === 'function')
        ? document.featurePolicy.allowsFeature('fullscreen') : null,
      signature: (() => {
        const el = document.getElementById('signature');
        if (!el) return { present: false };
        const style = getComputedStyle(el);
        const rect = el.getBoundingClientRect();
        return {
          present: true,
          text: el.textContent.trim(),
          visible: style.display !== 'none' && style.visibility !== 'hidden' &&
            Number(style.opacity) > 0 && rect.width > 0 && rect.height > 0,
        };
      })(),
    })`,
  );
}

async function requestFullscreen(page, frame) {
  return page.evaluate(
    frame.id,
    `(async () => {
      try {
        const p = document.documentElement.requestFullscreen();
        if (p && typeof p.then === 'function') await p;
        return { ok: document.fullscreenElement !== null, name: null, message: null };
      } catch (error) {
        return { ok: false, name: error.name, message: error.message };
      }
    })()`,
    { userGesture: true, awaitPromise: true, timeout: 8000 },
  );
}

test('边界：祖先否决时，本级声明允许也无法生效', { skip: SKIP, timeout: 60000 }, async (t) => {
  const instance = await startServer({ port: 0 });
  const browser = await Browser.launch();
  const page = await browser.newPage();
  t.after(async () => {
    await browser.close();
    await instance.close();
  });

  await page.goto(`${instance.url}labs/ancestor-veto.html`);
  await delay(800);
  const frames = await page.frames();
  const middle = frames.find((frame) => frame.url.includes('/labs/veto-middle.html'));
  const leaf = frames.find((frame) => frame.url.includes('/previews/attribution-primary.html'));
  assert.ok(middle, '中间层应加载');
  assert.ok(leaf, '被否决的内页应加载');

  const middleLocalAllow = await page.evaluate(
    middle.id,
    `document.getElementById('leaf-under-veto').getAttribute('allow')`,
  );
  assert.equal(middleLocalAllow, 'fullscreen', '中间层确实向内声明允许');

  const info = await leafInfo(page, leaf);
  assert.equal(info.fullscreenEnabled, false, '祖先禁止时有效权限必须关闭');
  assert.equal(info.allowsFeature, false);
  assert.equal(info.signature.visible, true, '内页签名仍应可见');
  assert.ok(info.signature.text.length > 0);

  const attempt = await requestFullscreen(page, leaf);
  assert.equal(attempt.ok, false, '不应获准全屏');
  assert.equal(attempt.name, 'TypeError');
  assert.match(attempt.message, /permissions policy/i);
});

test('边界：祖先允许的对照样例确实获准', { skip: SKIP, timeout: 60000 }, async (t) => {
  const instance = await startServer({ port: 0 });
  const browser = await Browser.launch();
  const page = await browser.newPage();
  t.after(async () => {
    await browser.close();
    await instance.close();
  });

  await page.goto(`${instance.url}labs/allowed-control.html`);
  await delay(800);
  const leaf = (await page.frames()).find((frame) => frame.url.includes('/previews/narration-primary.html'));
  assert.ok(leaf);
  const info = await leafInfo(page, leaf);
  assert.equal(info.fullscreenEnabled, true);
  const attempt = await requestFullscreen(page, leaf);
  assert.equal(attempt.ok, true, JSON.stringify(attempt));
  await page.evaluate(leaf.id, 'document.exitFullscreen().catch(() => {})', {
    userGesture: true,
    awaitPromise: true,
  });
});

test('边界：直接打开内页，签名可读、有效权限取决于当前上下文', { skip: SKIP, timeout: 60000 }, async (t) => {
  const instance = await startServer({ port: 0 });
  const browser = await Browser.launch();
  const page = await browser.newPage();
  t.after(async () => {
    await browser.close();
    await instance.close();
  });

  for (const path of [
    'previews/narration-primary.html',
    'previews/attribution-primary.html',
  ]) {
    await page.goto(`${instance.url}${path}`);
    const root = (await page.frames()).find((frame) => !frame.parentId);
    const info = await leafInfo(page, root);
    assert.equal(info.signature.visible, true, `${path} 签名应可见`);
    assert.ok(info.signature.text.length > 0);
    // 顶层文档不受 iframe 权限策略限制，这是浏览器的正常行为。
    assert.equal(info.fullscreenEnabled, true, `${path} 作为顶层文档时允许全屏`);
  }
});

test('边界：非法 group / mode / layout 参数不会导致异常或越权', { skip: SKIP, timeout: 60000 }, async (t) => {
  const instance = await startServer({ port: 0 });
  const browser = await Browser.launch();
  const page = await browser.newPage();
  const errors = [];
  page.connection.onMessage((message) => {
    if (message.sessionId && message.sessionId !== page.sessionId) return;
    if (message.method === 'Runtime.exceptionThrown') {
      errors.push(message.params.exceptionDetails?.exception?.description ?? 'exception');
    }
  });
  t.after(async () => {
    await browser.close();
    await instance.close();
  });

  await page.goto(`${instance.url}group.html?group=__proto__&mode=whatever`);
  await delay(400);
  const groupFrame = (await page.frames()).find((frame) => frame.url.includes('group.html'));
  const marker = await page.evaluate(groupFrame.id, 'document.documentElement.dataset.groupError ?? null');
  assert.equal(marker, 'unknown-group');
  assert.equal(
    await page.evaluate(groupFrame.id, 'document.querySelectorAll("iframe").length'),
    0,
    '未知分组不应渲染任何内页',
  );

  await page.goto(`${instance.url}index.html?layout=bogus&mode=bogus`);
  await page.waitForExpression(
    (await page.frames()).find((frame) => !frame.parentId).id,
    'document.documentElement.dataset.reportedLeaves === document.documentElement.dataset.leafTotal',
    { timeout: 20000 },
  );
  const snap = await page.evaluate(
    (await page.frames()).find((frame) => !frame.parentId).id,
    'window.__exhibitShell.snapshot()',
  );
  assert.equal(snap.layout, 'side-by-side', '非法 layout 回落默认');
  assert.equal(snap.mode, 'declared', '非法 mode 回落默认');
  assert.equal(snap.counts.attribution, 0, '署名组始终为零');
  assert.equal(snap.counts.narration, 2);
  assert.equal(errors.length, 0, `不应出现未捕获异常：${errors.join(' | ')}`);
});

test('边界：页面全程只访问本地 127.0.0.1', { skip: SKIP, timeout: 60000 }, async (t) => {
  const instance = await startServer({ port: 0 });
  const browser = await Browser.launch();
  const page = await browser.newPage();
  t.after(async () => {
    await browser.close();
    await instance.close();
  });

  await page.goto(`${instance.url}index.html`);
  await page.waitForExpression(
    (await page.frames()).find((frame) => !frame.parentId).id,
    'document.documentElement.dataset.reportedLeaves === document.documentElement.dataset.leafTotal',
    { timeout: 20000 },
  );

  const external = page.requests
    .map((entry) => entry.url)
    .filter((url) => !url.startsWith(instance.url) && !url.startsWith('about:') && !url.startsWith('data:'));
  assert.deepEqual(external, [], `不应请求任何外部地址：${external.join(', ')}`);
  assert.ok(page.requests.length >= 10, `应记录到本地请求：${page.requests.length}`);
  assert.equal(page.requestFailures.filter((f) => !f.canceled).length, 0);
});
