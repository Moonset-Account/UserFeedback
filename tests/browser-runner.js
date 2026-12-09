// =============================================================================
// tests/browser-runner.js —— 在真实浏览器中执行的核验运行器（无依赖）
// 由 tests/browser.test.html 以 ES Module 加载；结果写入 #test-results(JSON)，
// 供 scripts/run-browser-tests.sh 调用无头 Chrome --dump-dom 后解析。
// 也可以直接用本地静态服务打开 tests/browser.test.html 人工查看。
// =============================================================================

import { SAMPLE_DATA } from '../src/data/sample.js';
import {
  buildExportPayloads,
  buildPlan,
  collectInternalOnlyStrings,
  countOpeningTags,
  extractParenthesizedReadings
} from '../src/ruby/core.js';
import { renderPlanToDom } from '../src/ruby/render-dom.js';
import { downloadTextFile } from '../src/ruby/download.js';
import { stressData } from './fixtures.mjs';

const results = [];
const metrics = {};

function assert(condition, message) {
  if (!condition) throw new Error(message || '断言失败');
}
function eq(actual, expected, message) {
  if (!Object.is(actual, expected)) {
    throw new Error(`${message || '相等断言'}：期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`);
  }
}

async function check(name, fn) {
  try {
    await fn();
    results.push({ name, ok: true });
  } catch (error) {
    results.push({ name, ok: false, detail: String(error?.message || error) });
  }
}

function waitFor(predicate, timeoutMs = 12000, intervalMs = 50) {
  return new Promise((resolve, reject) => {
    const started = Date.now();
    const tick = () => {
      let value;
      try {
        value = predicate();
      } catch (error) {
        reject(error);
        return;
      }
      if (value) resolve(value);
      else if (Date.now() - started > timeoutMs) reject(new Error('等待条件超时'));
      else setTimeout(tick, intervalMs);
    };
    tick();
  });
}

async function main() {
  const data = SAMPLE_DATA;
  const plan = buildPlan(data);
  const payloads = buildExportPayloads(plan);
  const mount = document.getElementById('mount');

  // ---------- 1. 真实 DOM 原生 ruby 排版 ----------
  await check('浏览器：计划校验通过', () => {
    assert(plan.ok, JSON.stringify(plan.errors));
  });

  await check('浏览器：#mount 渲染 32 个 <ruby> 与 32 个 <rt>', () => {
    renderPlanToDom(mount, plan);
    eq(mount.querySelectorAll('ruby').length, 32, 'ruby 数');
    eq(mount.querySelectorAll('rt').length, 32, 'rt 数');
  });

  await check('浏览器：整词 ruby 16 个、分读单字 ruby 16 个', () => {
    eq(mount.querySelectorAll('ruby[data-mode="whole"]').length, 16);
    eq(mount.querySelectorAll('ruby[data-mode="split"]').length, 16);
    eq(mount.querySelectorAll('ruby[data-occ]').length, 32);
  });

  await check('浏览器：排版后 #mount 后代元素 68 ≤ 128（含容器 69）', () => {
    const descendants = mount.querySelectorAll('*').length;
    eq(descendants, 68, '后代元素数');
    assert(descendants <= 128, '超过 128 上限');
    assert(mount.querySelectorAll('ruby,rt,p').length === 68);
  });

  await check('浏览器：o01“生物”整词注音跟随完整词', () => {
    const ruby = mount.querySelector('ruby[data-occ="o01"]');
    assert(ruby, '缺少 o01 ruby');
    eq(ruby.tagName, 'RUBY');
    eq(ruby.getAttribute('data-mode'), 'whole');
    assert(ruby.firstChild && ruby.firstChild.nodeType === Node.TEXT_NODE, '首子节点应为文本');
    eq(ruby.firstChild.textContent, '生物');
    const rt = ruby.querySelector('rt');
    eq(rt.textContent, 'せいぶつ');
    eq(ruby.textContent, '生物せいぶつ');
  });

  await check('浏览器：o14“生物”分读为相邻两个 ruby，各跟各字', () => {
    const rubies = [...mount.querySelectorAll('ruby[data-occ="o14"]')];
    eq(rubies.length, 2);
    eq(rubies[0].textContent, '生せい');
    eq(rubies[0].querySelector('rt').textContent, 'せい');
    eq(rubies[1].textContent, '物ぶつ');
    eq(rubies[1].querySelector('rt').textContent, 'ぶつ');
    eq(rubies[0].nextElementSibling, rubies[1], '两个分读 ruby 应相邻');
    eq(rubies[0].parentNode, rubies[1].parentNode);
  });

  await check('浏览器：完成实际排版（尺寸非零且 rt 字号小于正文）', () => {
    const ruby = mount.querySelector('ruby[data-occ="o01"]');
    const rt = ruby.querySelector('rt');
    const rubyRect = ruby.getBoundingClientRect();
    const rtRect = rt.getBoundingClientRect();
    assert(rubyRect.width > 0 && rubyRect.height > 0, `ruby 尺寸异常 ${JSON.stringify(rubyRect)}`);
    assert(rtRect.width > 0 && rtRect.height > 0, `rt 尺寸异常 ${JSON.stringify(rtRect)}`);
    const rubyFont = parseFloat(getComputedStyle(ruby).fontSize);
    const rtFont = parseFloat(getComputedStyle(rt).fontSize);
    assert(rtFont > 0 && rtFont < rubyFont, `rt 字号应小于 ruby：${rtFont} vs ${rubyFont}`);
  });

  // ---------- 2. 下载片段经 DOMParser 真实解析 ----------
  await check('浏览器：导出 HTML 片段可解析且元素数 ≤ 128', () => {
    const doc = new DOMParser().parseFromString(payloads.html.content, 'text/html');
    const snippet = doc.querySelector('section.ruby-reader-snippet');
    assert(snippet, '缺少 section.ruby-reader-snippet 根节点');
    eq(snippet.querySelectorAll('*').length, 68, '片段后代元素数');
    assert(countOpeningTags(payloads.html.content) === 69, '字符串开标签计数（含根）');
    assert(snippet.querySelectorAll('ruby').length === 32);
    assert(snippet.querySelectorAll('rt').length === 32);
    assert(doc.querySelector('script') === null);
    assert(doc.querySelector('[onerror]') === null);
  });

  await check('浏览器：下载片段与页面排版的 ruby 文本序列完全一致', () => {
    const doc = new DOMParser().parseFromString(payloads.html.content, 'text/html');
    const liveTexts = [...mount.querySelectorAll('ruby')].map((r) => r.textContent);
    const exportTexts = [...doc.querySelectorAll('section.ruby-reader-snippet ruby')].map((r) => r.textContent);
    assert(JSON.stringify(liveTexts) === JSON.stringify(exportTexts), 'live/export ruby 文本序列不一致');
    eq(liveTexts.length, 32);
  });

  await check('浏览器：导出载荷不含任何内部专用串（数据最小化）', () => {
    const forbidden = collectInternalOnlyStrings(data);
    const leakedHtml = forbidden.filter((s) => payloads.html.content.includes(s));
    const leakedTxt = forbidden.filter((s) => payloads.txt.content.includes(s));
    assert(leakedHtml.length === 0, `HTML 泄漏：${leakedHtml.join(' | ')}`);
    assert(leakedTxt.length === 0, `TXT 泄漏：${leakedTxt.join(' | ')}`);
    const parsedText = new DOMParser().parseFromString(payloads.html.content, 'text/html').documentElement.textContent;
    const leakedDom = forbidden.filter((s) => parsedText.includes(s));
    assert(leakedDom.length === 0, `解析后文本泄漏：${leakedDom.join(' | ')}`);
  });

  await check('浏览器：纯文本括号组 32 个且与计划读音顺序一致', () => {
    const groups = extractParenthesizedReadings(payloads.txt.content);
    eq(groups.length, 32);
    assert(!/[（）]/.test(payloads.txt.content), '存在全角括号');
    assert(payloads.txt.content.includes('生物(せいぶつ)'));
    assert(payloads.txt.content.includes('生(せい)物(ぶつ)'));
  });

  // ---------- 3. 下载链路（Blob + 锚点）间谍核验 ----------
  await check('浏览器：downloadTextFile 生成正确 Blob 并触发带文件名的下载锚点', async () => {
    const originalCreate = URL.createObjectURL;
    const originalClick = HTMLAnchorElement.prototype.click;
    const captured = {};
    URL.createObjectURL = (blob) => {
      captured.blob = blob;
      return 'blob:browser-test-capture';
    };
    HTMLAnchorElement.prototype.click = function captureClick() {
      captured.anchor = this;
    };
    try {
      const returned = downloadTextFile(payloads.txt.filename, payloads.txt.content, payloads.txt.mime);
      assert(captured.anchor, '未调用锚点 click');
      eq(captured.anchor.download, payloads.txt.filename);
      eq(captured.anchor.href, 'blob:browser-test-capture');
      assert(captured.blob instanceof Blob, 'createObjectURL 未收到 Blob');
      eq(captured.blob.type, payloads.txt.mime);
      eq(await captured.blob.text(), payloads.txt.content);
      assert(returned.blob === captured.blob);
    } finally {
      URL.createObjectURL = originalCreate;
      HTMLAnchorElement.prototype.click = originalClick;
    }
  });

  // ---------- 4. 浏览器性能：1200 位置真实 DOM 渲染 ----------
  await check('浏览器性能：1200 复词位置 DOM 渲染在 800ms 内', () => {
    const stress = stressData(1200);
    const stressPlan = buildPlan(stress);
    assert(stressPlan.ok, JSON.stringify(stressPlan.errors.slice(0, 3)));
    const detached = document.createElement('div');
    const started = performance.now();
    renderPlanToDom(detached, stressPlan);
    const elapsed = performance.now() - started;
    eq(detached.querySelectorAll('ruby').length, 1800);
    assert(elapsed < 800, `渲染耗时 ${elapsed.toFixed(1)}ms 超过 800ms`);
    console.log(`[browser-perf] 1200 位置 DOM 渲染 ${elapsed.toFixed(1)}ms`);
  });

  // ---------- 5. 真实入口 index.html 端到端（同源 iframe） ----------
  const frame = document.getElementById('app-frame');
  await check('端到端：iframe 中真实 index.html 启动并暴露应用句柄', async () => {
    await waitFor(() => frame.contentWindow && frame.contentWindow.RubyReaderApp, 15000);
    const app = frame.contentWindow.RubyReaderApp;
    assert(app.plan.ok, JSON.stringify(app.plan.errors));
  });

  await runAppEndToEnd(frame);

  // ---------- 汇总写回 ----------
  const pass = results.filter((r) => r.ok).length;
  const fail = results.length - pass;
  const summary = { status: fail === 0 ? 'pass' : 'fail', pass, fail, total: results.length, metrics, results };
  document.getElementById('test-results').textContent = JSON.stringify(summary);
  const summaryEl = document.getElementById('test-summary');
  summaryEl.dataset.status = summary.status;
  summaryEl.dataset.pass = String(pass);
  summaryEl.dataset.fail = String(fail);
  summaryEl.textContent = `浏览器核验：${pass} 通过 / ${fail} 失败（共 ${results.length} 项）`;
  document.getElementById('report').textContent =
    results.map((r) => `${r.ok ? 'PASS' : 'FAIL'}  ${r.name}${r.detail ? ` —— ${r.detail}` : ''}`).join('\n') +
    `\n\n总计：${pass} 通过 / ${fail} 失败`;
  document.title = `BROWSER_TESTS_${fail === 0 ? 'PASS' : 'FAIL'}_${pass}_${fail}`;
  window.__BROWSER_TEST_DONE__ = summary;
}

async function runAppEndToEnd(frame) {
  const win = frame.contentWindow;
  const doc = frame.contentDocument;
  const app = win.RubyReaderApp;

  await check('端到端：真实入口 #reader 渲染 32 ruby 且元素 68 ≤ 128', () => {
    eq(doc.querySelectorAll('#reader ruby').length, 32);
    eq(doc.querySelectorAll('#reader rt').length, 32);
    const count = doc.querySelectorAll('#reader *').length;
    eq(count, 68);
    assert(count <= 128);
  });

  await check('端到端：真实入口徽标显示 68 / 128，自检报告全部通过', () => {
    const badge = doc.getElementById('budget-badge').textContent;
    assert(badge.includes('68') && badge.includes('128'), `徽标文本：${badge}`);
    const report = doc.getElementById('selfcheck-report').textContent;
    assert(report.includes('结论：全部核验通过'), `自检报告：${report.slice(0, 400)}`);
    assert(!report.includes('FAIL'), '自检报告含 FAIL');
    assert(doc.getElementById('render-summary').textContent.includes('24'));
  });

  await check('端到端：默认整页元素数保持精简（信息项，上限按 #reader 口径强制）', () => {
    const total = doc.querySelectorAll('*').length;
    metrics.appDocumentElementsProofClosed = total;
    // 静态壳 + 排版结果 + 自检文本节点所在 pre 等；校对表未构建时应在 140 以内。
    assert(total <= 140, `默认整页元素 ${total} 超出精简预期 140`);
  });

  await check('端到端：校对员视图默认收起且未构建内部音表 DOM', () => {
    assert(doc.getElementById('proof-panel').hidden === true);
    eq(doc.querySelectorAll('#proof-table-mount table').length, 0);
  });

  await check('端到端：打开校对视图后渲染 23 条内部音表且可见内部异读', () => {
    doc.getElementById('btn-proof').click();
    assert(doc.getElementById('proof-panel').hidden === false);
    const rows = doc.querySelectorAll('#proof-table-mount tbody tr');
    eq(rows.length, Object.keys(app.data.internalTable).length);
    const mountText = doc.getElementById('proof-table-mount').textContent;
    assert(mountText.includes('なまもの'), '校对表应显示内部异读 なまもの');
    assert(mountText.includes('にっぽん'), '校对表应显示内部异读 にっぽん');
    assert(mountText.includes('校对备注'), '校对表应显示内部备注');
    // 再次点击收起。
    doc.getElementById('btn-proof').click();
    assert(doc.getElementById('proof-panel').hidden === true);
  });

  await check('端到端：点击“下载 HTML”走真实按钮链路，载荷经最小化核验', async () => {
    const captured = {};
    const originalCreate = win.URL.createObjectURL;
    const originalClick = win.HTMLAnchorElement.prototype.click;
    win.URL.createObjectURL = (blob) => {
      captured.htmlBlob = blob;
      return 'blob:e2e-html';
    };
    win.HTMLAnchorElement.prototype.click = function capture() {
      captured.anchor = this;
    };
    try {
      doc.getElementById('btn-export-html').click();
      assert(captured.anchor, '下载锚点未点击');
      eq(captured.anchor.download, 'japanese-reader-ruby-fragment.html');
      const text = await captured.htmlBlob.text();
      eq(text, app.payloads.html.content);
      eq((text.match(/<ruby\b/g) || []).length, 32);
      const forbidden = collectInternalOnlyStrings(app.data);
      const leaked = forbidden.filter((s) => text.includes(s));
      assert(leaked.length === 0, `真实下载链路 HTML 泄漏：${leaked.join(' | ')}`);
    } finally {
      win.URL.createObjectURL = originalCreate;
      win.HTMLAnchorElement.prototype.click = originalClick;
    }
  });

  await check('端到端：点击“下载 TXT”按钮得到半角括号纯文本且无内部串', async () => {
    const captured = {};
    const originalCreate = win.URL.createObjectURL;
    const originalClick = win.HTMLAnchorElement.prototype.click;
    win.URL.createObjectURL = (blob) => {
      captured.txtBlob = blob;
      return 'blob:e2e-txt';
    };
    win.HTMLAnchorElement.prototype.click = function capture() {
      captured.anchor = this;
    };
    try {
      doc.getElementById('btn-export-txt').click();
      eq(captured.anchor.download, 'japanese-reader-plain.txt');
      const text = await captured.txtBlob.text();
      eq(text, app.payloads.txt.content);
      eq(extractParenthesizedReadings(text).length, 32);
      const forbidden = collectInternalOnlyStrings(app.data);
      const leaked = forbidden.filter((s) => text.includes(s));
      assert(leaked.length === 0, `真实下载链路 TXT 泄漏：${leaked.join(' | ')}`);
    } finally {
      win.URL.createObjectURL = originalCreate;
      win.HTMLAnchorElement.prototype.click = originalClick;
    }
  });
}

main().catch((error) => {
  const summary = { status: 'error', pass: 0, fail: 1, total: 1, results: [{ name: 'runner 致命错误', ok: false, detail: String(error?.stack || error) }] };
  document.getElementById('test-results').textContent = JSON.stringify(summary);
  document.getElementById('test-summary').dataset.status = 'fail';
  document.getElementById('report').textContent = String(error?.stack || error);
  document.title = 'BROWSER_TESTS_FAIL';
});
