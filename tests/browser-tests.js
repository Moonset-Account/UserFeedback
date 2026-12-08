// tests/browser-tests.js —— 浏览器测试页逻辑：先跑共享套件，再对 index.html 做 iframe 冒烟。
import { createRunner } from './harness.js';
import { defineSuite, perfLines } from './suite.js';

const $ = (id) => document.getElementById(id);
const resultsEl = $('results');
const finalEl = $('final-result');

function addRow(name, ok, detail = '') {
  const row = document.createElement('div');
  row.className = `row ${ok ? 'pass' : 'fail'}`;
  const mark = document.createElement('span');
  mark.className = 'mark';
  mark.textContent = ok ? 'PASS' : 'FAIL';
  const body = document.createElement('div');
  body.className = 'name';
  body.textContent = name;
  if (detail) {
    const err = document.createElement('pre');
    err.className = 'err';
    err.textContent = detail;
    body.appendChild(err);
  }
  row.append(mark, body);
  resultsEl.appendChild(row);
  return row;
}

function waitFor(condition, { timeoutMs = 15000, intervalMs = 60 } = {}) {
  return new Promise((resolve, reject) => {
    const started = Date.now();
    const timer = setInterval(() => {
      let value = false;
      try {
        value = condition();
      } catch {
        value = false;
      }
      if (value) {
        clearInterval(timer);
        resolve(true);
      } else if (Date.now() - started > timeoutMs) {
        clearInterval(timer);
        reject(new Error(`等待条件超时（${timeoutMs}ms）`));
      }
    }, intervalMs);
  });
}

async function runIframeSmoke() {
  const checks = [];
  const record = (name, fn) => {
    try {
      const result = fn();
      if (result === false) throw new Error('断言返回 false');
      checks.push({ name, ok: true });
      addRow(name, true);
    } catch (error) {
      checks.push({ name, ok: false, error: error?.stack || String(error) });
      addRow(name, false, error?.message || String(error));
    }
  };

  const host = $('iframe-host');
  const iframe = document.createElement('iframe');
  iframe.src = '../index.html';
  iframe.title = 'index.html 入口冒烟';
  host.appendChild(iframe);

  await waitFor(() => Boolean(iframe.contentWindow?.__draftApp?.ready));
  const win = iframe.contentWindow;
  const doc = iframe.contentDocument;

  await waitFor(() => doc.querySelectorAll('.seg-cell').length === 32);
  record('入口冒烟：index.html 初始渲染 32 个段位格', () => doc.querySelectorAll('.seg-cell').length === 32);
  record('入口冒烟：初始原文字节指标为 1536 B', () => {
    const text = doc.getElementById('m-original').textContent;
    return text.includes('1,536') || text.includes('1536');
  });
  record('入口冒烟：页面标题包含题面关键词', () => doc.title.includes('48') && doc.title.includes('版本隔离'));

  const headline = win.__draftApp.api.verifyHeadline();
  record('入口冒烟：verifyHeadline —— 事故/对照/两版/45段四场景全过', () =>
    headline.incident.pass && headline.checkpointCounterpart.pass && headline.twoVersion.pass && headline.replay45.pass);
  record('入口冒烟：两版本总量 3072 B 且隔离成立', () =>
    headline.twoVersion.totalUniqueBodyBytes === 3072 && headline.twoVersion.totalWireBodyBytes === 3072 && headline.twoVersion.isolationOk);
  record('入口冒烟：事故基线 70 帧 / 多传 1824 B / 唯一 1536 B', () =>
    headline.incident.framesSent === 70 &&
    headline.incident.wireBodyBytes === 3360 &&
    headline.incident.extraWireBytes === 1824 &&
    headline.incident.uniqueBodyBytes === 1536);
  record('入口冒烟：45 段回放 45 帧 / 2160 B 且拼回一致', () =>
    headline.replay45.frameEntries === 45 && headline.replay45.wireBodyBytes === 2160 && headline.replay45.roundTripOk);

  const replay = win.__draftApp.api.verifyReplay45();
  record('入口冒烟：api.verifyReplay45 直接调用通过', () => replay.pass === true);

  return checks;
}

async function main() {
  const runner = createRunner();
  defineSuite(runner);

  const summary = $('summary');
  const pillTotal = $('pill-total');
  const pillPass = $('pill-pass');
  const pillFail = $('pill-fail');

  const { pass, fail, total } = await runner.run({
    onResult(result) {
      addRow(result.name, result.ok, result.ok ? '' : result.error);
    },
  });

  pillTotal.textContent = `共享套件 ${pass}/${total} 通过`;
  pillPass.hidden = pass === 0;
  pillPass.textContent = `PASS ${pass}`;
  pillFail.hidden = fail === 0;
  pillFail.textContent = `FAIL ${fail}`;
  summary.appendChild(pillPass);
  summary.appendChild(pillFail);

  if (perfLines.length > 0) {
    const perf = $('perf');
    perf.hidden = false;
    perf.textContent = '--- 性能记录 ---\n' + perfLines.map((l) => l.replace(/^\[perf\]\s*/, '')).join('\n');
  }

  let iframePass = 0;
  let iframeFail = 0;
  let iframeError = null;
  try {
    const checks = await runIframeSmoke();
    iframePass = checks.filter((c) => c.ok).length;
    iframeFail = checks.length - iframePass;
  } catch (error) {
    iframeError = error;
    addRow('入口冒烟：iframe 加载或 API 就绪超时', false, error?.stack || String(error));
    iframeFail += 1;
  }

  const totalPass = pass + iframePass;
  const totalFail = fail + iframeFail;
  const allPass = totalFail === 0;

  finalEl.setAttribute('data-pass', String(totalPass));
  finalEl.setAttribute('data-fail', String(totalFail));
  finalEl.className = allPass ? '' : '';
  finalEl.style.color = allPass ? 'var(--green)' : 'var(--red)';
  finalEl.textContent = allPass
    ? `BROWSER_TESTS_PASS · 共 ${totalPass} 项检查全部通过（共享套件 ${pass} + 入口冒烟 ${iframePass}）`
    : `BROWSER_TESTS_FAIL · ${totalPass} 通过 / ${totalFail} 失败${iframeError ? `；${iframeError.message}` : ''}`;
  document.title = allPass ? 'BROWSER_TESTS_PASS' : 'BROWSER_TESTS_FAIL';

  const banner = document.createElement('div');
  banner.id = 'browser-check-marker';
  banner.setAttribute('data-browser-result', allPass ? 'pass' : 'fail');
  banner.textContent = allPass ? 'BROWSER_TESTS_PASS' : 'BROWSER_TESTS_FAIL';
  document.body.appendChild(banner);
}

main().catch((error) => {
  finalEl.setAttribute('data-fail', '1');
  finalEl.textContent = `BROWSER_TESTS_FAIL · 测试页自身异常：${error?.message || error}`;
  document.title = 'BROWSER_TESTS_FAIL';
  console.error(error);
});
