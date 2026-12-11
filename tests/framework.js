// 浏览器内测试框架：通过隔离 iframe 启动真实的 index.html，
// 所有断言都作用于真实 DOM 与真实渲染结果（getBoundingClientRect / 计算样式）。
export function wait(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export function nextFrame() {
  return new Promise((resolve) => requestAnimationFrame(() => resolve()));
}

export function assert(cond, msg) {
  if (!cond) throw new Error(msg || '断言失败');
}

export function eq(actual, expected, msg = '') {
  if (!Object.is(actual, expected)) {
    throw new Error(`${msg} 期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`);
  }
}

export function approx(actual, expected, tolerance, msg = '') {
  if (Math.abs(actual - expected) > tolerance) {
    throw new Error(`${msg} 期望 ≈${expected}(±${tolerance})，实际 ${actual}`);
  }
}

const liveApps = new Set();

export async function launchApp(options = {}) {
  const host = document.getElementById('iframes');
  const iframe = document.createElement('iframe');
  iframe.setAttribute('title', `app-${options.loadMode || 'manual'}-${options.width || 900}`);
  iframe.style.width = `${options.width || 900}px`;
  iframe.style.height = `${options.height || 720}px`;
  iframe.style.border = '0';
  iframe.src = `../index.html?loadMode=${encodeURIComponent(options.loadMode || 'manual')}`;
  host.appendChild(iframe);

  await new Promise((resolve, reject) => {
    iframe.addEventListener('load', resolve, { once: true });
    iframe.addEventListener('error', reject, { once: true });
  });

  const win = iframe.contentWindow;
  for (let i = 0; i < 100; i += 1) {
    if (win.__screening) break;
    await wait(10);
  }
  if (!win.__screening) throw new Error('应用测试 API 未就绪');
  await wait(20);

  const doc = iframe.contentDocument;
  const q = (sel) => doc.querySelector(sel);
  const qa = (sel) => [...doc.querySelectorAll(sel)];
  const rect = (sel) => {
    const el = typeof sel === 'string' ? q(sel) : sel;
    const r = el.getBoundingClientRect();
    return { top: r.top, left: r.left, width: r.width, height: r.bottom - r.top, bottom: r.bottom };
  };
  const app = {
    iframe, win, doc, api: win.__screening, q, qa, rect,
    destroy() {
      liveApps.delete(app);
      iframe.remove();
    }
  };
  liveApps.add(app);
  return app;
}

function destroyAllApps() {
  for (const app of [...liveApps]) app.destroy();
}

const TEST_TIMEOUT_MS = 15000;

export async function runSuites(suites) {
  const results = [];
  for (const suite of suites) {
    for (const test of suite.tests) {
      const started = performance.now();
      const record = { suite: suite.name, name: test.name, status: 'pass', error: null, durationMs: 0 };
      let timer = null;
      try {
        await Promise.race([
          test.fn(),
          new Promise((_, reject) => {
            timer = setTimeout(() => reject(new Error(`用例超过 ${TEST_TIMEOUT_MS}ms 未完成`)), TEST_TIMEOUT_MS);
          })
        ]);
      } catch (err) {
        record.status = 'fail';
        record.error = err && err.message ? err.message : String(err);
      } finally {
        clearTimeout(timer);
        destroyAllApps(); // 含超时场景：统一回收，避免离屏 iframe 与定时器泄漏
      }
      record.durationMs = Math.round(performance.now() - started);
      results.push(record);
      renderRow(record);
    }
  }
  return results;
}

function renderRow(record) {
  const tbody = document.querySelector('#results tbody');
  const tr = document.createElement('tr');
  tr.className = record.status;
  tr.innerHTML = `<td>${record.suite}</td><td>${record.name}</td><td>${record.status.toUpperCase()}</td>
    <td>${record.durationMs}</td><td>${record.error ? escapeHtml(record.error) : ''}</td>`;
  tbody.appendChild(tr);
}

function escapeHtml(str) {
  return str.replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
}
