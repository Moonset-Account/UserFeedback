/**
 * browser-tests.js — tests.html 运行的真实 DOM 端到端测试。
 *
 * 与 Node 纯逻辑测试互补：这里在浏览器真实解析 32 段合成页面，
 * 直接调用生产导出/核验代码（exporter.js），覆盖正常路径、边界条件与负面对照。
 * 结果渲染到页面，并暴露 window.__BROWSER_TEST_RESULTS__ 供无头运行读取。
 */

import { SAMPLE_HTML, PARAGRAPH_SPECS, READINGS } from '../../src/core/sample-data.js';
import {
  getParagraphs,
  resolveParagraphContext,
  exportExcerpt,
  verifyExcerpt,
  runPipeline,
} from '../../src/core/exporter.js';
import {
  scanResidue,
  scrubEditorText,
  isEditorAttribute,
  isEditorTagName,
} from '../../src/core/editor.js';
import {
  dirForLang,
  effectiveLangFromChain,
  directionFromChain,
  tokenizeText,
  readingFor,
  normalizeLookupWord,
} from '../../src/core/langdir.js';

// ---------- 极简测试框架 ----------
const results = [];
function test(name, fn) {
  const t0 = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
  try {
    const detail = fn();
    results.push({ name, ok: true, ms: Math.round(((performance.now ? performance.now() : Date.now()) - t0) * 100) / 100, detail: detail || '' });
  } catch (err) {
    results.push({ name, ok: false, error: err && err.stack ? err.stack : String(err), ms: 0 });
  }
}
function assert(cond, msg) {
  if (!cond) throw new Error(msg || '断言失败');
}
function eq(actual, expected, msg) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) throw new Error(`${msg || '相等断言失败'}\n  期望: ${e}\n  实际: ${a}`);
}
function findCheck(report, pid, text) {
  const p = report.paragraphs.find((x) => x.pid === pid);
  if (!p) throw new Error(`报告中缺少段落 ${pid}`);
  const c = p.checks.find((x) => x.text === text);
  if (!c) throw new Error(`${pid} 中找不到词元 ${text}；现有: ${p.checks.map((x) => x.text).slice(0, 40).join('|')}`);
  return c;
}
function parseFragment(fragmentHtml) {
  const doc = new DOMParser().parseFromString(`<div id="t-root">${fragmentHtml}</div>`, 'text/html');
  return doc.getElementById('t-root');
}

// ---------- 搭建真实 DOM 夹具 ----------
const fixture = document.createElement('div');
fixture.id = 'browser-fixture';
fixture.hidden = true;
fixture.innerHTML = SAMPLE_HTML;
document.body.appendChild(fixture);
const root = fixture.querySelector('#sample-page');
const allPs = getParagraphs(root);
const byPid = new Map(allPs.map((p) => [p.getAttribute('data-pid'), p]));

// 手写的 32 段期望语境（独立于生成器循环，作为验收规格）。
const EXPECTED_CTX = {
  P01: ['zh-Hans', 'ltr'], P02: ['en', 'ltr'], P03: ['ar', 'rtl'], P04: ['zh-Hans', 'ltr'],
  P05: ['en', 'ltr'], P06: ['ar', 'rtl'], P07: ['zh-Hans', 'ltr'], P08: ['en', 'ltr'],
  P09: ['ar', 'rtl'], P10: ['zh-Hans', 'ltr'], P11: ['en', 'ltr'], P12: ['ar', 'rtl'],
  P13: ['zh-Hans', 'ltr'], P14: ['en', 'ltr'], P15: ['ar', 'rtl'], P16: ['zh-Hans', 'ltr'],
  P17: ['en', 'ltr'], P18: ['ar', 'rtl'], P19: ['zh-Hans', 'ltr'], P20: ['en', 'ltr'],
  P21: ['ar', 'rtl'], P22: ['zh-Hans', 'ltr'], P23: ['en', 'ltr'], P24: ['ar', 'rtl'],
  P25: ['zh-Hans', 'ltr'], P26: ['en', 'ltr'], P27: ['ar', 'rtl'], P28: ['zh-Hans', 'ltr'],
  P29: ['en', 'ltr'], P30: ['ar', 'rtl'], P31: ['zh-Hans', 'ltr'], P32: ['en', 'ltr'],
};

// 全量修复流水线（多个用例共享）。
const fullRun = runPipeline(root, allPs, READINGS, 'preserve');

// ================= 测试用例 =================

test('T01 样例结构：恰好 32 段，P01..P32 连续且唯一', () => {
  assert(allPs.length === 32, `段落数=${allPs.length}，期望 32`);
  const pids = allPs.map((p) => p.getAttribute('data-pid'));
  eq(pids, Array.from({ length: 32 }, (_, i) => `P${String(i + 1).padStart(2, '0')}`), 'PID 序列');
  assert(new Set(pids).size === 32, 'PID 唯一');
  eq(PARAGRAPH_SPECS.length, 32, '规格表也是 32 条');
});

test('T02 32 段有效语言/方向与手写期望表一致（继承外祖先）', () => {
  for (const [pid, want] of Object.entries(EXPECTED_CTX)) {
    const ctx = resolveParagraphContext(byPid.get(pid));
    eq([ctx.lang, ctx.dir], want, `${pid} 原位置语境`);
  }
  // P01 直接继承 <main lang="zh-Hans" dir="ltr">
  const p01Chain = [];
  let el = byPid.get('P01');
  while (el) { p01Chain.push(el.tagName); el = el.parentElement; }
  assert(p01Chain.includes('MAIN'), 'P01 祖先含 MAIN');
  // P04 中间 bridge 的 lang/dir 为空字符串，必须穿透到 section.ctx-zh
  const bridge = byPid.get('P04').parentElement;
  assert(bridge.classList.contains('bridge-empty'), 'P04 父级是 bridge');
  eq([bridge.getAttribute('lang'), bridge.getAttribute('dir')], ['', ''], 'bridge 空属性');
  eq(resolveParagraphContext(byPid.get('P04')), { lang: 'zh-Hans', dir: 'ltr' }, '空属性穿透');
});

test('T03 清除前基线：源页确实包含各类私人编辑者标记与编号', () => {
  assert(root.querySelectorAll('editor-note').length === 8, `editor-note=${root.querySelectorAll('editor-note').length}`);
  assert(root.querySelectorAll('.editor-mark').length === 6, 'editor-mark 数量');
  assert(root.querySelectorAll('[data-editor-id]').length === 17, `data-editor-id=${root.querySelectorAll('[data-editor-id]').length}`);
  assert(root.querySelectorAll('[data-editor-number]').length === 6, 'data-editor-number 数量');
  assert(byPid.get('P07').hasAttribute('data-editor-id'), 'P07 <p> 自身挂编辑属性');
  assert(byPid.get('P31').hasAttribute('data-editor-id'), 'P31 <p> 自身挂编辑属性');
  assert(root.innerHTML.includes('<!-- editor-id: ED-02 -->'), 'P02 编辑注释');
  assert(root.textContent.includes('【编辑者编号：10】'), 'P10 正文裸编号');
  assert(root.innerHTML.includes('ED-000') && root.innerHTML.includes('ED-999'), '页头/页脚编号');
  // 行内语言切换上也挂了编辑属性（P13）
  const p13Span = byPid.get('P13').querySelector('span[lang="ar"]');
  assert(p13Span && p13Span.hasAttribute('data-editor-id'), 'P13 阿拉伯语 span 带编辑属性');
});

test('T04 正常路径：全量 32 段修复版导出，报告 pass 且全部比对为零差异', () => {
  const r = fullRun.report;
  assert(r.pass, `报告未通过：${JSON.stringify(r.totals)}`);
  eq(r.totals.paragraphs, 32, '报告段落数');
  assert(r.totals.tokens >= 300, `词元总数=${r.totals.tokens}（应数百）`);
  eq(r.totals.langMismatches, 0, '语言差异');
  eq(r.totals.dirMismatches, 0, '方向差异');
  eq(r.totals.readingMismatches, 0, '读音差异');
  eq(r.totals.textMismatches, 0, '段落文本差异');
  eq(r.residue.length, 0, '残留扫描命中');
  assert(r.totals.byLang.ar >= 40, `阿拉伯词元数=${r.totals.byLang.ar}`);
  assert(r.totals.byLang['zh-Hans'] >= 80, `汉字词元数=${r.totals.byLang['zh-Hans']}`);
  assert(r.totals.byLang.en >= 80, `英语词元数=${r.totals.byLang.en}`);
});

test('T05 导出产物：32 段齐全、每段盖写正确 lang/dir、编辑标记零残留且正文保留', () => {
  const h = fullRun.result.fragmentHtml;
  const docRoot = parseFragment(h);
  eq(docRoot.querySelectorAll('p[data-pid]').length, 32, '导出段落数');
  for (const rep of fullRun.report.paragraphs) {
    const ep = docRoot.querySelector(`p[data-pid="${rep.pid}"]`);
    assert(ep, `导出缺少 ${rep.pid}`);
    eq([ep.getAttribute('lang'), ep.getAttribute('dir')], rep.expectedCtx, `${rep.pid} 物化语境`);
  }
  for (const banned of ['<editor', 'data-editor', 'editor-mark', 'class="editor', '<!--', 'ED-0', 'ED-1', 'ED-2', 'ED-3', 'EDITOR-', '编辑者编号：']) {
    assert(!h.includes(banned), `导出 HTML 仍含禁用串：${banned}`);
  }
  for (const kept of ['مرحبا', 'وراثة', 'Runtime', '逐词核对', '与原位置一致', 'يمين إلى يسار', '合成输入']) {
    assert(h.includes(kept), `导出丢失应保留正文：${kept}`);
  }
  // 独立扫描器对导出片段也必须干净
  eq(scanResidue(h).length, 0, 'scanResidue 导出片段');
  eq(scanResidue(fullRun.result.documentHtml).length, 0, 'scanResidue 完整文档');
});

test('T06 逐词手写抽查：阿语首词/行内英语/汉字拼音/覆盖继承均正确', () => {
  const c1 = findCheck(fullRun.report, 'P03', 'عند');
  eq([c1.expectedLang, c1.expectedDir, c1.expectedReading], ['ar', 'rtl', 'inda'], 'P03 عند');
  assert(c1.ok, 'P03 عند 源/导出一致');

  const c2 = findCheck(fullRun.report, 'P03', 'lang');
  eq([c2.expectedLang, c2.expectedDir, c2.expectedReading], ['en', 'ltr', '/læŋ/'], 'P03 行内 lang');
  const c3 = findCheck(fullRun.report, 'P03', 'dir');
  eq([c3.expectedLang, c3.expectedDir], ['en', 'ltr'], 'P03 行内 dir');

  for (const [ch, py] of [['逐', 'zhú'], ['词', 'cí'], ['核', 'hé'], ['对', 'duì']]) {
    const c = findCheck(fullRun.report, 'P06', ch);
    eq([c.expectedLang, c.expectedDir, c.expectedReading], ['zh-Hans', 'ltr', py], `P06 汉字 ${ch}`);
    assert(c.ok, `P06 ${ch} 一致`);
  }

  const c4 = findCheck(fullRun.report, 'P04', 'وراثة');
  eq([c4.expectedLang, c4.expectedDir, c4.expectedReading], ['ar', 'rtl', 'wiratha'], 'P04 行内阿语词');

  const c5 = findCheck(fullRun.report, 'P31', 'يمين');
  eq([c5.expectedLang, c5.expectedDir, c5.expectedReading], ['ar', 'rtl', 'yamin'], 'P31 阿语短语');
  const c6 = findCheck(fullRun.report, 'P31', 'RTL');
  eq([c6.expectedLang, c6.expectedDir, c6.expectedReading], ['en', 'ltr', '/ˌɑːr-tiː-ˈel/'], 'P31 行内 RTL');

  // 带音符的阿语词面（P12 يُطبَّق / حلّان）读音仍可经归一化命中
  const p12 = fullRun.report.paragraphs.find((p) => p.pid === 'P12');
  const c7 = p12.checks.find((c) => normalizeLookupWord(c.text) === 'حلان');
  assert(c7, 'P12 带音符词元存在');
  eq(c7.expectedReading, 'hallan', '音符归一化读音');
  assert(c7.ok, '音符词元源/导出一致');
});

test('T07 防御性清除边界：挂在保留段落上的编辑属性被剥、嵌套编辑标签被删、语言属性保留', () => {
  const docRoot = parseFragment(fullRun.result.fragmentHtml);
  const p07 = docRoot.querySelector('p[data-pid="P07"]');
  assert(!p07.hasAttribute('data-editor-id'), 'P07 编辑属性已剥');
  assert(p07.getAttribute('data-pid') === 'P07', 'P07 段落保留');
  assert(p07.textContent.includes('私人编辑者编号'), 'P07 普通正文保留（无编号）');

  const p13 = docRoot.querySelector('p[data-pid="P13"]');
  const arSpan = p13.querySelector('span[lang="ar"]');
  assert(arSpan && arSpan.textContent.includes('مرحبا'), 'P13 阿语 span 与词保留');
  assert(!arSpan.hasAttribute('data-editor-id'), 'P13 span 编辑属性已剥');

  const p14 = docRoot.querySelector('p[data-pid="P14"]');
  assert(!p14.innerHTML.includes('editor-note'), 'P14 嵌套 editor-note 已删');
  assert(!p14.innerHTML.includes('ED-14'), 'P14 嵌套编号文本已删');
  const rt = p14.querySelector('span[lang="en"]');
  assert(rt && rt.textContent.includes('Runtime'), 'P14 行内英语 Runtime 保留');

  const p10 = docRoot.querySelector('p[data-pid="P10"]');
  assert(!p10.textContent.includes('编辑者编号：10'), 'P10 裸编号已擦洗');
  assert(p10.textContent.includes('逐词核对'), 'P10 正文保留');
});

test('T08 边界：非连续、乱序子集 [P31,P03,P14] 按文档序导出且全部核验通过', () => {
  const subset = [byPid.get('P31'), byPid.get('P03'), byPid.get('P14')];
  const run = runPipeline(root, subset, READINGS, 'preserve');
  assert(run.report.pass, `子集报告未通过：${JSON.stringify(run.report.totals)}`);
  eq(run.report.paragraphs.map((p) => p.pid), ['P03', 'P14', 'P31'], '按文档序输出');
  const root2 = parseFragment(run.result.fragmentHtml);
  eq(Array.from(root2.querySelectorAll('p[data-pid]')).map((p) => p.dataset.pid), ['P03', 'P14', 'P31'], 'DOM 顺序');
  eq(run.report.residue.length, 0, '子集零残留');
  assert(!run.result.fragmentHtml.includes('ED-31'), 'P31 段落级 ED-31 已清除');
  assert(run.result.fragmentHtml.includes('Runtime') && run.result.fragmentHtml.includes('عند'), '跨语境内容都在');
});

test('T09 边界：空选择不抛错，空片段报告通过且零残留', () => {
  const emptyExport = exportExcerpt(root, [], { mode: 'preserve' });
  const emptyReport = verifyExcerpt(root, [], emptyExport, READINGS);
  eq(emptyExport.fragmentHtml, '', '空片段');
  eq(emptyReport.totals.paragraphs, 0, '0 段报告');
  assert(emptyReport.pass, '空选择视为通过（UI 另有拦截提示）');
  eq(emptyReport.residue.length, 0, '空片段无残留');
});

test('T10 负面对照：朴素导出确实丢失阿语语境（证明测试有判别力），但编辑标记同样清零', () => {
  const naive = runPipeline(root, allPs, READINGS, 'naive');
  assert(!naive.report.pass, '朴素导出报告应当不通过');
  const p3 = naive.report.paragraphs.find((p) => p.pid === 'P03');
  assert(p3.mismatches.length > 0, 'P03 存在不一致词元');
  const w = p3.checks.find((c) => c.text === 'عند');
  eq([w.expectedLang, w.actualLang], ['ar', 'und'], '朴素导出 lang 丢失到 und');
  eq([w.expectedDir, w.actualDir], ['rtl', 'ltr'], '朴素导出 dir 丢失到 ltr（题面缺陷）');
  // 行内显式 dir=ltr 的英语词仍一致——说明差异精确来自语境继承而非分词错误
  const langWord = p3.checks.find((c) => c.text === 'lang');
  assert(langWord.ok, '行内自带 dir 的英语词在朴素导出中仍一致');
  eq(naive.report.residue.length, 0, '朴素模式也完成编辑清除');
  const docRoot = parseFragment(naive.result.fragmentHtml);
  const p3el = docRoot.querySelector('p[data-pid="P03"]');
  assert(!p3el.hasAttribute('lang') && !p3el.hasAttribute('dir'), '朴素 P03 无语境盖写');
  // 修复版同一词必须一致（对照）
  const fixedW = findCheck(fullRun.report, 'P03', 'عند');
  assert(fixedW.ok && fixedW.actualLang === 'ar' && fixedW.actualDir === 'rtl', '修复版恢复 ar/rtl');
});

test('T11 读音覆盖：全量词元在合成读音表中 100% 命中', () => {
  const allChecks = fullRun.report.paragraphs.flatMap((p) => p.checks);
  const missing = allChecks.filter((c) => c.expectedReading === null || c.expectedReading === undefined);
  eq(missing.length, 0, `缺读音词元：${missing.slice(0, 12).map((c) => `${c.expectedLang}|${c.text}`).join(', ')}`);
  assert(allChecks.length > 300, '词元规模');
});

test('T12 性能边界：全量导出+核验在 3000ms 内完成', () => {
  const t0 = performance.now();
  const r = runPipeline(root, allPs, READINGS, 'preserve');
  const ms = Math.round((performance.now() - t0) * 100) / 100;
  assert(r.report.pass, '性能轮次仍通过');
  assert(ms < 3000, `耗时 ${ms}ms 超过 3000ms 阈值`);
  return `耗时 ${ms}ms / ${r.report.totals.tokens} 词元`;
});

test('T13 纯函数：语言→方向映射与祖先链解析边界', () => {
  eq(dirForLang('ar'), 'rtl');
  eq(dirForLang('he'), 'rtl');
  eq(dirForLang('fa-IR'), 'rtl');
  eq(dirForLang('ur'), 'rtl');
  eq(dirForLang('zh-Hans'), 'ltr');
  eq(dirForLang('en'), 'ltr');
  eq(dirForLang('und'), 'ltr');
  eq(effectiveLangFromChain([{ lang: '' }, { lang: null }, { lang: 'ar' }]), 'ar', '空 lang 穿透');
  eq(effectiveLangFromChain([{ lang: 'en' }, { lang: 'ar' }]), 'en', '最近 lang 优先');
  eq(effectiveLangFromChain([]), 'und', '无链 → und');
  eq(directionFromChain([{ dir: 'ltr' }, { lang: 'ar', dir: 'rtl' }], 'ar'), 'ltr', '最近显式 dir 优先');
  eq(directionFromChain([{ lang: 'ar' }, { dir: '' }], 'ar'), 'rtl', '空 dir 穿透到语言推导');
  eq(directionFromChain([{ dir: 'auto' }], 'ar'), 'rtl', 'auto 回退语言脚本');
  eq(directionFromChain([{ dir: 'rtl' }], 'en'), 'rtl', '显式 dir 覆盖语言推导');
});

test('T14 纯函数：分词规则覆盖汉字/阿语/英语/数字/混排', () => {
  eq(tokenizeText('你好').map((t) => t.text), ['你', '好']);
  eq(tokenizeText('مرحبا بالعالم').map((t) => t.text), ['مرحبا', 'بالعالم']);
  eq(tokenizeText('Hello world 123').map((t) => t.text), ['Hello', 'world', '123']);
  eq(tokenizeText('中文ABC').map((t) => t.text), ['中', '文', 'ABC']);
  eq(tokenizeText('').length, 0);
});

test('T15 编辑器规则：属性/标签判定与文本擦洗的正常+边界', () => {
  eq(isEditorTagName('EDITOR-NOTE'), true);
  eq(isEditorTagName('editor:note'), true);
  eq(isEditorTagName('p'), false);
  eq(isEditorAttribute('data-editor-id', 'ED-9'), true);
  eq(isEditorAttribute('data-editor-number', '6'), true);
  eq(isEditorAttribute('lang', 'ar'), false);
  eq(isEditorAttribute('dir', 'rtl'), false);
  eq(isEditorAttribute('id', 'editor-note-3'), true);
  eq(isEditorAttribute('id', 'p03'), false);
  eq(scrubEditorText('正文【编辑者编号：42】结束'), '正文结束');
  eq(scrubEditorText('see ED-07 now'), 'see now');
  eq(scrubEditorText('Editor id 12 dropped').includes('Editor id 12'), false);
  assert(scrubEditorText('The editor tags remain in prose.').includes('editor tags remain'), '普通英文 prose 不被擦洗');
  assert(scrubEditorText('私人编辑者标签是正文内容').includes('编辑者标签'), '无编号中文 prose 不被擦洗');
});

test('T16 残留扫描：正常正文零误报，八类标记必命中', () => {
  const clean = 'The exporter removes editor tags and editor comments. 私人编辑者标签是内容。 <p lang="ar" dir="rtl">مرحبا بالعالم</p>';
  eq(scanResidue(clean).length, 0, '正常多语言正文误报');
  assert(scanResidue('<editor-note data-editor-id="ED-01">x</editor-note>').some((f) => f.rule === 'editor-tag'), '标签规则');
  assert(scanResidue('<p data-editor-number="9">9</p>').some((f) => f.rule === 'editor-data-attr'), '属性规则');
  assert(scanResidue('<!-- editor: ED-02 -->').some((f) => f.rule === 'html-comment'), '注释规则');
  assert(scanResidue('see ED-07 now').some((f) => f.rule === 'ed-id'), 'ED 编号规则');
  assert(scanResidue('【编辑者编号：42】').some((f) => f.rule === 'editor-cn-bracket'), '中文括号规则');
  assert(scanResidue('编辑者编号 7').some((f) => f.rule === 'editor-cn-number'), '中文编号规则');
  eq(scanResidue('<p lang="zh-Hans">多语言</p>').length, 0, '中文正常标记');
});

test('T17 读音解析：大小写、完整标签与主标签回退', () => {
  eq(readingFor(READINGS, 'en', 'AS'), '/æz/');
  eq(readingFor(READINGS, 'zh-Hans', '多'), 'duō');
  eq(readingFor(READINGS, 'ar', 'عند'), 'inda');
  eq(readingFor(READINGS, 'xx', '不存在的词'), null);
});

test('T18 入口文档：index.html 提供挂载点、样式与模块脚本（经本地 HTTP 读取）', () => {
  const xhr = new XMLHttpRequest();
  xhr.open('GET', './index.html', false);
  xhr.send();
  assert(xhr.status === 200, `index.html HTTP ${xhr.status}（请通过本地静态服务打开 tests.html）`);
  const html = xhr.responseText;
  for (const token of ['id="source-stage"', 'id="preview-frame"', 'id="paragraph-reports"', 'src="./src/app.js"', 'href="./src/styles.css"']) {
    assert(html.includes(token), `index.html 缺少 ${token}`);
  }
});

// ---------- 渲染结果 ----------
const passed = results.filter((r) => r.ok).length;
const failed = results.length - passed;
window.__BROWSER_TEST_RESULTS__ = { passed, failed, results };

const summary = document.getElementById('test-summary');
summary.className = `test-summary ${failed === 0 ? 'pass' : 'fail'}`;
summary.textContent = `TEST_RESULT pass=${passed} fail=${failed} · 共 ${results.length} 组用例（真实 DOM 流水线）`;

const out = document.getElementById('test-output');
out.innerHTML = results.map((r) => `
  <div class="test-case ${r.ok ? 'pass' : 'fail'}">
    <div class="tc-name">${r.ok ? '✅' : '❌'} ${escapeHtml(r.name)}
      <span style="color:var(--muted);font-weight:400;font-size:12px">${r.ms ? `· ${r.ms}ms` : ''}</span>
    </div>
    ${r.ok && r.detail ? `<div class="tc-detail">${escapeHtml(r.detail)}</div>` : ''}
    ${r.ok ? '' : `<div class="tc-err">${escapeHtml(r.error || 'unknown error')}</div>`}
  </div>`).join('');

function escapeHtml(s) {
  return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

// 供无头驱动在渲染完成后读取
document.title = failed === 0 ? `BROWSER_TESTS_PASS ${passed}` : `BROWSER_TESTS_FAIL ${failed}`;
console.log(`[browser-tests] pass=${passed} fail=${failed}`);
