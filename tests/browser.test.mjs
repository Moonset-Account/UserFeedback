// 真实浏览器验收：用本机 Chrome（无头模式）走一遍展陈壳。
// 浏览器只访问 127.0.0.1 上的本地合成样例；不联网、不安装依赖。
import test from 'node:test';
import assert from 'node:assert/strict';
import { startServer } from '../server.mjs';
import { Browser, delay, findChrome } from './helpers/chrome.mjs';

const HAS_BROWSER = Boolean(findChrome());
const SKIP = HAS_BROWSER
  ? false
  : '未找到本机 Chrome/Chromium；可通过 CHROME_PATH 指定后重跑 tests/browser.test.mjs';

const LEAF_EXPECTATION = {
  narration: { expected: true },
  attribution: { expected: false },
};

function attachment(page) {
  const errors = [];
  const unsubscribe = page.connection.onMessage((message) => {
    if (message.sessionId && message.sessionId !== page.sessionId) return;
    if (message.method === 'Runtime.exceptionThrown') {
      errors.push(
        message.params.exceptionDetails?.exception?.description ??
          message.params.exceptionDetails?.text ??
          'unknown',
      );
    }
    if (message.method === 'Log.entryAdded' && message.params.entry.level === 'error') {
      errors.push(message.params.entry.text);
    }
    if (message.method === 'Network.loadingFailed' && !message.params.canceled) {
      errors.push(`network: ${message.params.errorText} (${message.params.type})`);
    }
  });
  return { errors, unsubscribe };
}

async function loadShell(page, origin, { layout, mode }) {
  await page.goto(`${origin}index.html`);
  const root = (await page.frames()).find((frame) => !frame.parentId);
  await page.evaluate(
    root.id,
    `(() => {
      const form = document.getElementById('controls');
      const layoutInput = form.querySelector('input[name="layout"][value="${layout}"]');
      const modeInput = form.querySelector('input[name="mode"][value="${mode}"]');
      layoutInput.checked = true;
      modeInput.checked = true;
      form.dispatchEvent(new Event('change', { bubbles: true }));
      return true;
    })()`,
  );
  await page.waitForExpression(
    root.id,
    'document.documentElement.dataset.reportedLeaves === document.documentElement.dataset.leafTotal',
    { timeout: 20000 },
  );
}

async function snapshot(page) {
  const frames = await page.frames();
  const root = frames.find((frame) => !frame.parentId);
  return page.evaluate(root.id, 'window.__exhibitShell.snapshot()');
}

async function leafFrames(page) {
  const frames = await page.frames();
  return frames.filter((frame) => frame.url.includes('/previews/'));
}

async function leafState(page, frame) {
  return page.evaluate(
    frame.id,
    `({
      groupId: document.body.dataset.groupId,
      leafId: document.body.dataset.leafId,
      fullscreenEnabled: document.fullscreenEnabled,
      allowsFeature: (document.featurePolicy && typeof document.featurePolicy.allowsFeature === 'function')
        ? document.featurePolicy.allowsFeature('fullscreen')
        : null,
      supportsFullscreen: typeof document.documentElement.requestFullscreen === 'function',
      signatureText: (document.getElementById('signature')?.textContent || '').trim(),
      signatureVisible: (() => {
        const el = document.getElementById('signature');
        if (!el) return false;
        const style = getComputedStyle(el);
        const rect = el.getBoundingClientRect();
        return style.display !== 'none' && style.visibility !== 'hidden' &&
          Number(style.opacity) > 0 && rect.width > 0 && rect.height > 0;
      })(),
      buttonDisabled: document.getElementById('request')?.disabled ?? null,
    })`,
  );
}

async function tryRequestFullscreen(page, frame) {
  return page.evaluate(
    frame.id,
    `(async () => {
      try {
        const promise = document.documentElement.requestFullscreen();
        if (promise && typeof promise.then === 'function') await promise;
        return { ok: true, fullscreenElement: document.fullscreenElement ? 'present' : null };
      } catch (error) {
        return { ok: false, name: error.name, message: error.message };
      }
    })()`,
    { userGesture: true, awaitPromise: true, timeout: 8000 },
  );
}

async function exitFullscreen(page, frame) {
  await page
    .evaluate(frame.id, 'document.exitFullscreen().catch(() => {})', {
      userGesture: true,
      awaitPromise: true,
      timeout: 5000,
    })
    .catch(() => {});
  await delay(200);
}

for (const layout of ['side-by-side', 'swapped']) {
  for (const mode of ['declared', 'silent']) {
    test(`浏览器验收：${layout} / ${mode}`, { skip: SKIP, timeout: 90000 }, async (t) => {
      const instance = await startServer({ port: 0 });
      const browser = await Browser.launch({ log: (line) => console.error('[chrome]', line) });
      const page = await browser.newPage();
      const { errors, unsubscribe } = attachment(page);
      t.after(async () => {
        unsubscribe();
        await browser.close();
        await instance.close();
      });

      await loadShell(page, instance.url, { layout, mode });

      const snap = await snapshot(page);
      assert.equal(snap.layout, layout);
      assert.equal(snap.mode, mode);
      assert.equal(Object.keys(snap.leaves).length, 4, '四个内页都应回报状态');
      assert.equal(errors.filter((line) => !/favicon/i.test(line)).length, 0, `不应有页面错误：${errors.join(' | ')}`);

      // 组页顺序与配置一致。
      const rootFrames = (await page.frames()).find((frame) => !frame.parentId);
      const order = await page.evaluate(
        rootFrames.id,
        `Array.from(document.querySelectorAll('#stage .exhibit-group')).map((el) => el.dataset.groupId)`,
      );
      assert.deepEqual(
        order,
        layout === 'swapped' ? ['attribution', 'narration'] : ['narration', 'attribution'],
      );

      const frames = await leafFrames(page);
      assert.equal(frames.length, 4, '两组共四个内页 iframe');

      // 二级组页实际写出的 allow 属性：silent 模式必须一个都不写。
      const groupFrames = (await page.frames()).filter((frame) => frame.url.includes('/group.html'));
      assert.equal(groupFrames.length, 2);
      for (const groupFrame of groupFrames) {
        const allowances = await page.evaluate(
          groupFrame.id,
          `Array.from(document.querySelectorAll('iframe')).map((el) => ({
            leafId: el.dataset.leafId,
            allow: el.getAttribute('allow'),
            src: el.getAttribute('src'),
          }))`,
        );
        assert.equal(allowances.length, 2, '每个组页嵌入两页');
        const groupId = await page.evaluate(groupFrame.id, 'window.__exhibitGroup.groupId');
        for (const entry of allowances) {
          if (mode === 'silent') {
            assert.equal(entry.allow, null, `${groupId}/${entry.leafId} 在 silent 模式下不得写 allow`);
          } else {
            assert.equal(
              entry.allow,
              groupId === 'narration' ? 'fullscreen' : "fullscreen 'none'",
              `${groupId}/${entry.leafId} 的 allow 应等于分组声明`,
            );
          }
        }
      }

      for (const frame of frames) {
        const info = await leafState(page, frame);
        const expectation = LEAF_EXPECTATION[info.groupId];
        assert.ok(expectation, `未知分组 ${info.groupId}`);
        assert.equal(
          info.fullscreenEnabled,
          expectation.expected,
          `${info.leafId} 的有效全屏应为 ${expectation.expected}`,
        );
        assert.equal(
          info.allowsFeature,
          expectation.expected,
          `${info.leafId} 的 featurePolicy 应一致`,
        );
        assert.ok(info.signatureText.length > 0, `${info.leafId} 必须有签名文字`);
        assert.equal(info.signatureVisible, true, `${info.leafId} 的签名必须可见`);
        assert.equal(
          info.buttonDisabled,
          !expectation.expected,
          `${info.leafId} 的申请按钮状态应与有效权限一致`,
        );

        const result = await tryRequestFullscreen(page, frame);
        if (expectation.expected) {
          assert.equal(result.ok, true, `${info.leafId} 应能获准全屏：${JSON.stringify(result)}`);
          assert.equal(result.fullscreenElement, 'present');
          await exitFullscreen(page, frame);
        } else {
          assert.equal(result.ok, false, `${info.leafId} 不应获准全屏`);
          assert.equal(result.name, 'TypeError');
          assert.match(result.message, /permissions policy/i);
        }
      }

      // 汇总计数必须来自浏览器读数。
      const grantedAfter = await snapshot(page);
      assert.equal(grantedAfter.counts.narration, 2, '讲解组两页都应有效获准');
      assert.equal(grantedAfter.counts.attribution, 0, '署名组获准全屏的文档数必须为零');

      // 内页签名在全部内页可见（包括 silent 模式）。
      for (const [key, state] of Object.entries(grantedAfter.leaves)) {
        assert.equal(state.signature.visible, true, `${key} 的签名应可见`);
        assert.ok(state.signature.text.length > 0, `${key} 的签名文本不应为空`);
      }
    });
  }
}
