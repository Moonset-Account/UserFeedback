// =============================================================================
// ruby/selfcheck.js —— 页面内即时核验（正常路径的关键不变量）
// 更深的边界 / 对抗 / 性能断言在 tests/core.test.mjs 与 tests/browser-runner.js。
// =============================================================================

import {
  RUBY_CAP_ELEMENTS,
  collectInternalOnlyStrings,
  countOpeningTags,
  extractParenthesizedReadings,
  planUnitToHtml
} from './core.js';

export function runSelfChecks({ data, plan, payloads, liveElementCount = 0 }) {
  const checks = [];
  const add = (name, ok, detail = '') => checks.push({ name, ok: Boolean(ok), detail });

  add('排版计划校验通过', plan?.ok === true,
    plan?.ok ? `错误 0 条` : (plan?.errors ?? []).map((e) => e.message).join('；'));

  const meta = data?.meta ?? {};
  add('复词出现位置为 24', plan?.stats?.occurrences === (meta.expectedOccurrences ?? 24),
    `实际 ${plan?.stats?.occurrences ?? 0} 处`);
  add('分读恰好 8 处', plan?.stats?.split === (meta.expectedSplit ?? 8),
    `整词 ${plan?.stats?.whole ?? 0} 处 · 分读 ${plan?.stats?.split ?? 0} 处`);

  const liveCount = Number(liveElementCount) || 0;
  add(`浏览器排版元素 ≤ ${RUBY_CAP_ELEMENTS}（#reader 后代）`, liveCount <= RUBY_CAP_ELEMENTS,
    `实测 ${liveCount} 个元素`);

  const exportTagCount = payloads ? countOpeningTags(payloads.html.content) : 0;
  add(`下载 HTML 片段元素 ≤ ${RUBY_CAP_ELEMENTS}（含根节点）`, exportTagCount <= RUBY_CAP_ELEMENTS,
    `实测 ${exportTagCount} 个开标签元素`);

  const txt = payloads?.txt.content ?? '';
  const groups = extractParenthesizedReadings(txt);
  add('纯文本每条公开读音恰为一个半角括号组',
    groups.length === plan?.stats?.readingUnits && !/[（）]/.test(txt),
    `括号组 ${groups.length} 个 · 读音单元 ${plan?.stats?.readingUnits ?? 0} 个 · 全角括号 ${/[（）]/.test(txt) ? '有' : '无'}`);

  const html = payloads?.html.content ?? '';
  const rubyCount = (html.match(/<ruby\b/g) ?? []).length;
  const rtCount = (html.match(/<rt>/g) ?? []).length;
  add('原生 ruby/rt 结构数量正确',
    rubyCount === plan?.stats?.rubyTags && rtCount === plan?.stats?.rtTags,
    `<ruby> ${rubyCount} · <rt> ${rtCount}`);

  // 数据最小化：所有内部异读 / 校对备注 / canary / 音表键名都不得出现在两个下载载荷中。
  const forbidden = collectInternalOnlyStrings(data);
  const leaked = forbidden.filter((s) => html.includes(s) || txt.includes(s));
  add('下载片段不含任何内部注音 / 未获准读法 / 内部标记',
    leaked.length === 0,
    leaked.length === 0 ? `已扫描 ${forbidden.length} 个内部专用串` : `泄漏：${leaked.slice(0, 3).join(' | ')}`);

  // 逐位置结构核对：分读位置的片段中不得出现该复词的整词读音标签；
  // 整词位置必须只有一个 <rt> 且内容为整词读音。
  let positionProblems = [];
  if (plan?.ok) {
    for (const paragraph of plan.paragraphs) {
      for (const seg of paragraph.segments) {
        if (seg.kind !== 'ruby') continue;
        const entry = data.internalTable[seg.key];
        const segHtml = planUnitToHtml(seg);
        const rtTexts = [...segHtml.matchAll(/<rt>([^<]*)<\/rt>/g)].map((m) => m[1]);
        if (seg.mode === 'whole') {
          if (rtTexts.length !== 1 || rtTexts[0] !== entry.whole) {
            positionProblems.push(`${seg.occ} 整词注音结构异常`);
          }
        } else {
          const expected = entry.chars.map((c) => c.reading);
          if (rtTexts.length !== expected.length || rtTexts.every((r, i) => r === expected[i]) === false) {
            positionProblems.push(`${seg.occ} 分读注音结构异常`);
          }
          if (segHtml.includes(`<rt>${entry.whole}</rt>`)) {
            positionProblems.push(`${seg.occ} 分读片段夹带整词读音`);
          }
        }
      }
    }
  }
  add('逐位置授权结构（整词随词 / 分读各跟各字）', positionProblems.length === 0,
    positionProblems.length === 0 ? '24 个位置全部符合授权' : positionProblems.join('；'));

  return { checks, allPass: checks.every((c) => c.ok) };
}

export function formatSelfCheckReport(result) {
  const lines = result.checks.map((c) => `${c.ok ? 'PASS' : 'FAIL'}  ${c.name}${c.detail ? ` —— ${c.detail}` : ''}`);
  lines.push('');
  lines.push(result.allPass ? '结论：全部核验通过。' : '结论：存在未通过项，请先修复。');
  return lines.join('\n');
}
