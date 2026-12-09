// src/verify.js
// 统一核验：Node 测试、浏览器内测试页、UI 核验面板共用同一套断言，
// 避免“测试一套标准、页面另一套标准”。

import { findForbiddenTokens } from './exporter.js';
import { INTERNAL_MARKER_TOKENS } from './samples.js';

/**
 * 对导出结果做不依赖 DOM 的结构/源码核验。
 * @param {object} result exportExcerpt 的返回值
 * @param {object} [ctx]
 * @param {string[]} [ctx.forbiddenTokens] 额外/替换禁用词
 * @param {number} [ctx.maxDescriptions=3] 整页独立替代说明上限（题面域为 3）
 * @param {Array<{id:string, reading?:string, typ?:string, plain?:string}>} [ctx.records]
 *        样例 ground truth；提供时逐式比对所选读法原文。
 * @param {'typographic'|'plain'} [ctx.mode]
 */
export function checkExport(result, ctx = {}) {
  const checks = [];
  const add = (id, label, pass, detail = '') => {
    checks.push({ id, label, pass: Boolean(pass), detail: String(detail) });
  };

  const tokens = ctx.forbiddenTokens || INTERNAL_MARKER_TOKENS;
  const maxDescriptions = ctx.maxDescriptions ?? 3;
  const mode = ctx.mode || result.mode;

  add('no-parse-error', '源 MathML 解析与转换无错误', result.errors.length === 0,
    result.errors.map((e) => `${e.code}:${e.formulaId || ''}`).join('; ') || '无错误');

  add('formula-count', '公式数量与源文档 <math> 数量一致',
    result.stats.formulaCount === result.stats.mathCountInSource && result.formulas.length > 0,
    `源 ${result.stats.mathCountInSource} 式 / 导出 ${result.stats.formulaCount} 式`);

  add('real-mfrac', '每式保留真实 <mfrac><mn>分子</mn><mn>分母</mn></mfrac>',
    result.formulas.every((f) => f.num !== '' && f.den !== '' && f.mathHtml.includes('<mfrac>')
      && f.mathHtml.includes(`<mn>${f.num}</mn>`) && f.mathHtml.includes(`<mn>${f.den}</mn>`)),
    result.formulas.map((f) => `${f.id}=${f.num}/${f.den}`).join(', '));

  add('no-annotation-in-output', '导出源码已移除全部 MathML annotation/semantics',
    !/<annotation/i.test(result.documentHtml) && !/<semantics/i.test(result.documentHtml),
    '输出中无 annotation / semantics 标签');

  const leaks = findForbiddenTokens(result.documentHtml, tokens);
  add('internal-note-removed', '文档源码不出现内部校勘字样与金丝雀标记',
    leaks.length === 0,
    leaks.length ? `命中禁用词：${leaks.join('、')}` : `已扫描 ${tokens.length} 个内部标记词，0 命中`);

  // 未选中的另一种读法不应成为任何共享说明的文本。
  // 注意：不能对整份 HTML 做朴素子串匹配——调换扰动下，被保留的 mfrac 分子槽
  // 可能恰好含 '1/4' 这类字符串，id/计数中也含数字；这些是真实排版内容，不是说明泄漏。
  if (ctx.records && ctx.records.length === result.formulas.length) {
    const otherKey = mode === 'typographic' ? 'plain' : 'typ';
    const otherReadings = [...new Set(ctx.records.map((r) => r[otherKey]).filter(Boolean))];
    const descTexts = new Set(result.descriptions.map((d) => d.text));
    const leakedOther = otherReadings.filter((t) => descTexts.has(t));
    add('only-selected-reading', `替代说明只含所选读法（${mode}），不含另一种读法`,
      leakedOther.length === 0,
      leakedOther.length
        ? `未选读法成为说明文本：${leakedOther.join('、')}`
        : `说明区文本集合：${[...descTexts].join('，') || '∅'}`);
  }

  // 说明注册表与逐式引用完整性。
  const descById = new Map(result.descriptions.map((d) => [d.id, d]));
  let linkageOk = true;
  const linkageDetails = [];
  for (const f of result.formulas) {
    const d = f.descriptionId ? descById.get(f.descriptionId) : null;
    const ok = d && d.text === f.reading && f.reading !== '';
    if (!ok) linkageOk = false;
    linkageDetails.push(`${f.id}→${f.descriptionId || '∅'}「${f.reading || '∅'}」${ok ? '✓' : '✗'}`);
  }
  add('per-formula-link', '逐式 aria-describedby 指向的说明文本等于该式自选读法',
    linkageOk, linkageDetails.slice(0, 6).join(' | ') + (linkageDetails.length > 6 ? ` …共 ${linkageDetails.length} 式` : ''));

  // 与 ground truth 逐式比对（按 id 对齐，顺序无关的调换样例也能验证）。
  if (ctx.records) {
    const recordById = new Map(ctx.records.map((r) => [r.id, r]));
    let gtOk = true;
    const gtDetails = [];
    for (const f of result.formulas) {
      const rec = recordById.get(f.id);
      const expected = rec ? (mode === 'plain' ? rec.plain : rec.typ) : null;
      const ok = expected != null && f.reading === expected;
      if (!ok) gtOk = false;
      gtDetails.push(`${f.id}: 导出「${f.reading}」/ 应为「${expected}」${ok ? '✓' : '✗'}`);
    }
    add('ground-truth-match', '每式所选读法与随题合成记录逐式一致（含调换扰动）',
      gtOk, gtDetails.slice(0, 5).join(' | ') + (gtDetails.length > 5 ? ` …共 ${gtDetails.length} 式` : ''));
  }

  add('description-cap', `整页独立替代说明不超过 ${maxDescriptions} 份`,
    result.descriptions.length <= maxDescriptions,
    `实际 ${result.descriptions.length} 份：${result.descriptions.map((d) => `「${d.text}」×${d.count}`).join('，')}`);

  add('description-dedup', '相同读法只生成一份共享说明，引用计数覆盖全部公式',
    result.descriptions.every((d) => d.count >= 1)
      && result.descriptions.reduce((s, d) => s + d.count, 0) === result.formulas.length
      && new Set(result.descriptions.map((d) => d.text)).size === result.descriptions.length,
    result.descriptions.map((d) => `${d.id}=「${d.text}」×${d.count}`).join('; '));

  add('ids-unique', '说明节点 id 全局唯一且被引用',
    new Set(result.descriptions.map((d) => d.id)).size === result.descriptions.length
      && result.formulas.every((f) => !f.descriptionId || descById.has(f.descriptionId)),
    `${result.descriptions.length} 个说明 id 均唯一`);

  const passed = checks.filter((c) => c.pass).length;
  return { checks, passed, total: checks.length, allPass: passed === checks.length };
}

/**
 * 在真实渲染的 Document（iframe.contentDocument 或测试容器所属 document）上
 * 核验 DOM 关联、说明节点数量与 MathML 上下排版几何。
 */
export function checkLiveDocument(doc, result, { maxDescriptions = 3 } = {}) {
  const checks = [];
  const add = (id, label, pass, detail = '') => {
    checks.push({ id, label, pass: Boolean(pass), detail: String(detail) });
  };

  const altNodes = Array.from(doc.querySelectorAll('.pex-alt'));
  add('dom-alt-count', `DOM 中独立替代说明节点为 ${altNodes.length} 个（上限 ${maxDescriptions}）`,
    altNodes.length === result.descriptions.length && altNodes.length <= maxDescriptions,
    altNodes.map((n) => `#${n.id}「${n.textContent.trim()}」`).join('，'));

  let resolvedOk = true;
  const rows = [];
  for (const f of result.formulas) {
    const math = doc.querySelector(`math.pex-frac[data-formula-id="${cssEscape(f.id)}"]`);
    if (!math) { resolvedOk = false; rows.push(`${f.id}: math 节点缺失`); continue; }
    const ref = math.getAttribute('aria-describedby');
    const target = ref ? doc.getElementById(ref) : null;
    const actual = target ? target.textContent.replace(/\s+/g, ' ').trim() : null;
    const ok = ref === f.descriptionId && actual === f.reading;
    if (!ok) resolvedOk = false;
    rows.push(`${f.id}: aria-describedby=${ref || '∅'} → 「${actual ?? '∅'}」${ok ? '✓' : '✗'}`);
  }
  add('dom-aria-resolution', '浏览器 DOM 中逐式解析 aria-describedby 仅得该式所选读法',
    resolvedOk, rows.slice(0, 6).join(' | ') + (rows.length > 6 ? ` …共 ${rows.length} 式` : ''));

  // 所有 aria-describedby 引用都能解析到真实节点。
  const dangling = Array.from(doc.querySelectorAll('[aria-describedby]'))
    .filter((el) => !doc.getElementById(el.getAttribute('aria-describedby')))
    .map((el) => el.getAttribute('aria-describedby'));
  add('dom-no-dangling-ref', '不存在悬空的 aria-describedby 引用', dangling.length === 0,
    dangling.length ? `悬空 id：${dangling.join(',')}` : '全部引用可解析');

  // 真实排版几何：分子 mn 的包围盒必须在分母 mn 之上，且二者尺寸非零。
  const geometry = [];
  let layoutOk = true;
  let checked = 0;
  for (const math of Array.from(doc.querySelectorAll('math.pex-frac'))) {
    const mfrac = math.querySelector('mfrac');
    if (!mfrac) { layoutOk = false; geometry.push(`${math.dataset.formulaId}: 无 mfrac`); continue; }
    const mns = mfrac.querySelectorAll('mn');
    const numRect = mns[0] && mns[0].getBoundingClientRect();
    const denRect = mns[1] && mns[1].getBoundingClientRect();
    const ok = numRect && denRect
      && numRect.width > 0 && numRect.height > 0
      && denRect.width > 0 && denRect.height > 0
      && numRect.top < denRect.top - 0.5;
    if (!ok) layoutOk = false;
    checked += 1;
    if (checked <= 4) {
      geometry.push(`${math.dataset.formulaId}: 分子 top=${numRect ? Math.round(numRect.top) : '?'} h=${numRect ? Math.round(numRect.height) : '?'}；分母 top=${denRect ? Math.round(denRect.top) : '?'} h=${denRect ? Math.round(denRect.height) : '?'}`);
    }
  }
  add('dom-real-fraction-layout', `浏览器真实排出上下分式（${checked} 式几何全部满足分子在分母之上）`,
    layoutOk && checked === result.formulas.length && checked > 0,
    geometry.join(' | ') + (checked > 4 ? ` …共 ${checked} 式` : ''));

  // 渲染后序列化的文档源码同样不得含内部字样（防御性：DOM 中也从未落入）。
  const serialized = doc.documentElement ? doc.documentElement.outerHTML : '';
  const leaks = findForbiddenTokens(serialized);
  add('dom-source-clean', '渲染后文档序列化源码仍无内部校勘字样', leaks.length === 0,
    leaks.length ? `命中：${leaks.join('、')}` : 'outerHTML 扫描 0 命中');

  const passed = checks.filter((c) => c.pass).length;
  return { checks, passed, total: checks.length, allPass: passed === checks.length };
}

function cssEscape(value) {
  // data-formula-id 形如 f001，无需复杂转义；保留一个保守实现。
  return String(value).replace(/(["\\])/g, '\\$1');
}

/** 把核验结果渲染成 HTML 列表（UI 与测试页共用）。 */
export function renderCheckList(container, report, { title } = {}) {
  if (!container) return;
  const head = document.createElement('div');
  head.className = 'check-summary';
  head.dataset.allPass = String(report.allPass);
  head.textContent = `${title ? `${title}：` : ''}${report.passed}/${report.total} 项通过${report.allPass ? ' ✓' : ' ✗'}`;
  container.replaceChildren(head);
  const ul = document.createElement('ul');
  ul.className = 'check-list';
  for (const c of report.checks) {
    const li = document.createElement('li');
    li.className = `check-item ${c.pass ? 'is-pass' : 'is-fail'}`;
    const mark = document.createElement('span');
    mark.className = 'check-mark';
    mark.textContent = c.pass ? '✓' : '✗';
    const body = document.createElement('div');
    const label = document.createElement('div');
    label.className = 'check-label';
    label.textContent = c.label;
    const detail = document.createElement('div');
    detail.className = 'check-detail';
    detail.textContent = c.detail || '';
    body.append(label, detail);
    li.append(mark, body);
    ul.appendChild(li);
  }
  container.appendChild(ul);
}
