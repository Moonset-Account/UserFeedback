/**
 * run.js — Node 零依赖测试入口（Node 16 无 node:test，自带极简运行器）。
 * 运行：node tests/node/run.js   （或 npm test）
 *
 * 覆盖：
 *  - langdir / editor 纯函数的正常与边界条件；
 *  - 32 段合成样例的结构、语境循环、编辑标记基线；
 *  - 用标签感知的小段扫描还原行内 lang 继承，对全部词元做读音表覆盖率检查。
 * 真实浏览器 DOM 流水线测试见 tests.html（可由 tests/node/headless-browser.js 无头执行）。
 */

import assert from 'node:assert/strict';
import {
  dirForLang,
  effectiveLangFromChain,
  directionFromChain,
  tokenizeText,
  readingFor,
  normalizeText,
} from '../../src/core/langdir.js';
import {
  isEditorTagName,
  isEditorAttribute,
  scrubEditorText,
  scanResidue,
} from '../../src/core/editor.js';
import {
  PARAGRAPH_SPECS,
  SAMPLE_HTML,
  READINGS,
  CONTEXTS,
} from '../../src/core/sample-data.js';

const tests = [];
function test(name, fn) { tests.push({ name, fn }); }
function eq(actual, expected, msg) {
  assert.deepStrictEqual(actual, expected, `${msg || ''}\n  期望: ${JSON.stringify(expected)}\n  实际: ${JSON.stringify(actual)}`);
}

// ---------- 语言/方向规则 ----------
test('dirForLang：阿语系 rtl，中英与未定义 ltr', () => {
  eq(dirForLang('ar'), 'rtl');
  eq(dirForLang('he'), 'rtl');
  eq(dirForLang('iw'), 'rtl');
  eq(dirForLang('fa-IR'), 'rtl');
  eq(dirForLang('ur'), 'rtl');
  eq(dirForLang('zh-Hans'), 'ltr');
  eq(dirForLang('en-US'), 'ltr');
  eq(dirForLang('und'), 'ltr');
  eq(dirForLang(''), 'ltr');
});

test('effectiveLangFromChain：最近非空 lang 优先，空值穿透，全缺为 und', () => {
  eq(effectiveLangFromChain([{ lang: 'en' }, { lang: 'ar' }]), 'en');
  eq(effectiveLangFromChain([{ lang: '' }, { lang: null }, { lang: '  ' }, { lang: 'ar' }]), 'ar');
  eq(effectiveLangFromChain([{ lang: '' }, { dir: 'rtl' }]), 'und');
  eq(effectiveLangFromChain([]), 'und');
});

test('directionFromChain：显式 dir 优先、空/auto 穿透、缺失按语言推导', () => {
  eq(directionFromChain([{ dir: 'ltr' }, { lang: 'ar', dir: 'rtl' }], 'ar'), 'ltr');
  eq(directionFromChain([{ lang: 'ar', dir: 'rtl' }], 'ar'), 'rtl');
  eq(directionFromChain([{ lang: 'ar' }, { dir: '' }], 'ar'), 'rtl');
  eq(directionFromChain([{ dir: 'auto' }], 'ar'), 'rtl');
  eq(directionFromChain([{ dir: 'rtl' }], 'en'), 'rtl');
  eq(directionFromChain([{ lang: 'zh-Hans' }], 'zh-Hans'), 'ltr');
});

test('tokenizeText：汉字逐字、阿/英成词、数字独立、混排正确', () => {
  eq(tokenizeText('你好').map((t) => t.text), ['你', '好']);
  eq(tokenizeText('مرحبا بالعالم').map((t) => t.text), ['مرحبا', 'بالعالم']);
  eq(tokenizeText('Hello, world! 123').map((t) => t.text), ['Hello', 'world', '123']);
  eq(tokenizeText('中文ABC').map((t) => t.text), ['中', '文', 'ABC']);
  eq(tokenizeText('').length, 0);
  eq(tokenizeText(null).length, 0);
});

test('readingFor：大小写/音符归一、完整标签与主标签回退', () => {
  eq(readingFor(READINGS, 'en', 'AS'), '/æz/');
  eq(readingFor(READINGS, 'zh-Hans', '多'), 'duō');
  eq(readingFor(READINGS, 'ar', 'حلّان'), 'hallan'); // 带 shadda
  eq(readingFor(READINGS, 'ar', 'عند'), 'inda');
  eq(readingFor(READINGS, 'fr', 'x'), null);
});

test('normalizeText：折叠空白并 trim', () => {
  eq(normalizeText('  a\t\nb\n c '), 'a b c');
});

// ---------- 编辑者规则 ----------
test('isEditorTagName / isEditorAttribute 正常与边界', () => {
  assert.equal(isEditorTagName('EDITOR-NOTE'), true);
  assert.equal(isEditorTagName('editor:note'), true);
  assert.equal(isEditorTagName('editor'), true);
  assert.equal(isEditorTagName('section'), false);
  assert.equal(isEditorAttribute('data-editor-id', 'ED-9'), true);
  assert.equal(isEditorAttribute('data-editor-number', '6'), true);
  assert.equal(isEditorAttribute('data-editor-name', 'x'), true);
  assert.equal(isEditorAttribute('editor-id', '1'), true);
  assert.equal(isEditorAttribute('lang', 'ar'), false);
  assert.equal(isEditorAttribute('dir', 'rtl'), false);
  assert.equal(isEditorAttribute('data-context', 'ar'), false);
  assert.equal(isEditorAttribute('id', 'editor-note-3'), true);
  assert.equal(isEditorAttribute('id', 'P03'), false);
});

test('scrubEditorText：编号模式清除且不误伤普通正文', () => {
  eq(scrubEditorText('正文【编辑者编号：42】结束'), '正文结束');
  eq(scrubEditorText('编号【编辑者编号 7】'), '编号');
  eq(scrubEditorText('see ED-07 now'), 'see now');
  eq(scrubEditorText('EDITOR-17 done'), 'done');
  assert.ok(!scrubEditorText('Editor id 12').includes('12'));
  assert.equal(scrubEditorText('The editor tags remain in prose.'), 'The editor tags remain in prose.');
  assert.equal(scrubEditorText('私人编辑者标签是正文'), '私人编辑者标签是正文');
});

test('scanResidue：干净多语言正文零误报，八类规则命中', () => {
  const clean = 'The exporter removes editor tags and editor comments. 私人编辑者标签是内容。<p lang="ar" dir="rtl">مرحبا بالعالم</p>';
  eq(scanResidue(clean).length, 0);
  assert.ok(scanResidue('<editor-note data-editor-id="ED-01">x</editor-note>').some((f) => f.rule === 'editor-tag'));
  assert.ok(scanResidue('<p data-editor-number="9">').some((f) => f.rule === 'editor-data-attr'));
  assert.ok(scanResidue('<!-- editor: ED-02 -->').some((f) => f.rule === 'html-comment'));
  assert.ok(scanResidue('ED-07').some((f) => f.rule === 'ed-id'));
  assert.ok(scanResidue('【编辑者编号：42】').some((f) => f.rule === 'editor-cn-bracket'));
  assert.ok(scanResidue('编辑者编号 7').some((f) => f.rule === 'editor-cn-number'));
  eq(scanResidue('<p lang="zh-Hans">多语言</p>').length, 0);
});

// ---------- 样例结构 ----------
test('样例规格：恰好 32 段，PID 连续，语境严格按 zh/en/ar 循环', () => {
  eq(PARAGRAPH_SPECS.length, 32);
  PARAGRAPH_SPECS.forEach((s, i) => {
    eq(s.pid, `P${String(i + 1).padStart(2, '0')}`, `第 ${i + 1} 段 PID`);
    eq(s.ctx, ['zh', 'en', 'ar'][i % 3], `${s.pid} 语境循环`);
    assert.ok(s.html && s.html.length > 12, `${s.pid} 有正文`);
  });
});

test('生成的 SAMPLE_HTML 结构计数正确', () => {
  const pidCount = (SAMPLE_HTML.match(/data-pid="P\d{2}"/g) || []).length;
  eq(pidCount, 32, 'data-pid 出现 32 次');
  eq((SAMPLE_HTML.match(/<section class="ctx /g) || []).length, 31, 'P01 直接挂 main，其余 31 个 section');
  eq((SAMPLE_HTML.match(/<\/section>/g) || []).length, 31);
  assert.ok(SAMPLE_HTML.includes('lang="zh-Hans" dir="ltr"') , '根/main 中文语境');
  assert.ok(SAMPLE_HTML.includes('<section class="ctx ctx-ar" lang="ar" dir="rtl" data-context="ar">'), '阿语语境容器');
  assert.ok(SAMPLE_HTML.includes('<div class="bridge bridge-empty" lang="" dir="">'), 'P04 空属性 bridge');
});

test('样例包含全部关键编辑者基线标记', () => {
  for (const needle of [
    '<editor-note data-editor-id="ED-000"',
    'data-editor-id="ED-07"',
    'data-editor-id="ED-31"',
    'data-editor-id="ED-13">مرحبا',
    '<!-- editor-id: ED-02 -->',
    '<!-- editor-id: ED-32 -->',
    '【编辑者编号：10】',
    'class="editor-mark"',
    'ED-999',
  ]) {
    assert.ok(SAMPLE_HTML.includes(needle), `缺少基线标记: ${needle}`);
  }
});

test('样例含三种语言的真实文本与行内切换', () => {
  assert.ok(SAMPLE_HTML.includes('多语言页面导出局部节选'), '中文基线');
  assert.ok(SAMPLE_HTML.includes('Thirty-two paragraphs alternate'), '英语基线');
  assert.ok(SAMPLE_HTML.includes('عند تصدير مقطع'), '阿语基线');
  assert.ok(SAMPLE_HTML.includes('<span lang="zh-Hans" dir="ltr">逐词核对</span>'), '阿段内中文切换');
  assert.ok(SAMPLE_HTML.includes('<span lang="ar" dir="rtl">وراثة</span>'), '中段内阿语切换');
  assert.ok(SAMPLE_HTML.includes('<span lang="en" dir="ltr">Runtime'), '英段内嵌套编辑标签的行内词');
});

// ---------- 全量读音覆盖率（标签感知还原 lang 栈） ----------
function cleanSpecHtmlForCoverage(html) {
  return html
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/<editor-note\b[\s\S]*?<\/editor-note>/g, '')
    .replace(/<span class="editor-mark"[^>]*>[\s\S]*?<\/span>/g, '')
    .replace(/\s+data-editor-[a-z-]+="[^"]*"/g, '')
    .replace(/\s+editor-(?:id|number|name)="[^"]*"/g, '');
}

/** 极简标签扫描：维护 lang 栈，输出带有效语言的文本段（测试专用，不用于生产）。 */
function extractLangSegments(html, baseLang) {
  const segments = [];
  const stack = [baseLang];
  const re = /<!--[\s\S]*?-->|<\/?([a-zA-Z][\w:-]*)((?:\s+[^<>]*?)?)\/?>|([^<]+)/g;
  let m;
  while ((m = re.exec(html)) !== null) {
    const token = m[0];
    if (token.startsWith('<!--')) continue;
    if (m[1] !== undefined) {
      const isClose = token.startsWith('</');
      const selfClose = /\/>\s*$/.test(token);
      if (isClose) { stack.pop(); continue; }
      const langMatch = (m[2] || '').match(/\blang\s*=\s*(?:"([^"]*)"|'([^']*)')/i);
      const lang = langMatch ? (langMatch[1] || langMatch[2] || '').trim() : '';
      stack.push(lang || null);
      if (selfClose) stack.pop();
    } else if (m[3] !== undefined) {
      const lang = [...stack].reverse().find((l) => l) || 'und';
      segments.push({ text: m[3], lang });
    }
  }
  return segments;
}

test('读音表覆盖 32 段全部词元（按还原后的有效语言查表）', () => {
  const missing = [];
  let tokenTotal = 0;
  for (const spec of PARAGRAPH_SPECS) {
    const baseLang = CONTEXTS[spec.ctx].lang;
    const cleaned = cleanSpecHtmlForCoverage(spec.html);
    const segments = extractLangSegments(cleaned, baseLang);
    for (const seg of segments) {
      // 与浏览器流水线一致：先擦洗文本节点中的编辑者编号（如 P10 的【编辑者编号：10】）
      const cleanText = scrubEditorText(seg.text);
      for (const tok of tokenizeText(cleanText)) {
        tokenTotal += 1;
        if (readingFor(READINGS, seg.lang, tok.text) === null) {
          missing.push(`${spec.pid} ${seg.lang}|${tok.text}`);
        }
      }
    }
  }
  assert.ok(tokenTotal >= 300, `词元总数 ${tokenTotal} 应数百`);
  eq(missing.length, 0, `缺读音条目：\n${missing.slice(0, 30).join('\n')}`);
});

test('READINGS 键风格自检：所有键语言标签合法且值非空', () => {
  for (const [key, value] of Object.entries(READINGS)) {
    const sep = key.indexOf('|');
    assert.ok(sep > 0, `键缺少 | : ${key}`);
    const lang = key.slice(0, sep);
    assert.ok(['zh-Hans', 'en', 'ar'].includes(lang), `未知语言键 ${lang}`);
    assert.ok(typeof value === 'string' && value.length > 0, `读音值为空: ${key}`);
  }
});

// ---------- 运行 ----------
let pass = 0;
let fail = 0;
const failures = [];
for (const t of tests) {
  try {
    t.fn();
    pass += 1;
    console.log(`  ✓ ${t.name}`);
  } catch (err) {
    fail += 1;
    failures.push({ name: t.name, err });
    console.log(`  ✗ ${t.name}`);
    console.log(`    ${String(err && err.message ? err.message : err).split('\n').join('\n    ')}`);
  }
}
console.log(`\nNode 测试结果：${pass} passed, ${fail} failed（共 ${tests.length} 组）`);
if (fail > 0) {
  console.error('\n失败用例：');
  for (const f of failures) console.error(` - ${f.name}: ${f.err && f.err.message}`);
  process.exit(1);
}
