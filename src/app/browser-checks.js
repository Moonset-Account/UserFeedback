// Browser-side verification suite. Runs the same invariants as the Node suite
// and adds NATIVE browser SVG DOM checks: the serialized export is parsed with
// DOMParser as image/svg+xml, and url(#id) landings are resolved through the
// live document id index (the same resolution mechanism a rendered page uses).
//
// Used by index.html ("运行浏览器测试" button) and tests/browser-tests.html.

import { createLegendSet, createBoundarySet, createBuggyExport } from '../core/synthetic-fixtures.js';
import { mergeLegendFragments } from '../core/legend-merge.js';
import { verifyExportAgainstFragments, auditPrivatePaintRemoval, stopsMatch } from '../core/verify-export.js';

function collectStopsFromDom(gradientEl) {
  return Array.from(gradientEl.querySelectorAll('stop')).map((s) => ({
    offset: s.getAttribute('offset') ?? '0',
    color: s.getAttribute('stop-color') ?? s.getAttribute('color') ?? '',
    opacity: s.getAttribute('stop-opacity') ?? undefined,
  }));
}

function nativeDomAudit(svgText, fragments, { legacy = false } = {}) {
  const doc = new DOMParser().parseFromString(svgText, 'image/svg+xml');
  const parseError = doc.querySelector('parsererror');
  if (parseError) return { ok: false, fatal: 'DOMParser reported a parse error', rows: [] };

  const rows = [];
  const paintById = new Map();
  doc.querySelectorAll('linearGradient, radialGradient').forEach((g) => {
    const id = g.getAttribute('id');
    if (id && !paintById.has(id)) paintById.set(id, g); // first wins, like the browser
  });

  const groups = Array.from(doc.querySelectorAll('g[data-legend-index]'));
  let matchedLandings = 0;
  let totalLandings = 0;
  let crossColor = 0;

  for (const group of groups) {
    const i = Number(group.getAttribute('data-legend-index'));
    const fragment = fragments[i];
    const expectedStops = fragment?.expectedInkStops ?? [];
    const refEls = Array.from(group.querySelectorAll('[fill], [stroke], [style]'));
    for (const el of refEls) {
      const candidates = [el.getAttribute('fill'), el.getAttribute('stroke'), el.getAttribute('style')]
        .filter(Boolean)
        .map((v) => (v.match(/url\(\s*['"]?#([^)'"]+)/) || [])[1])
        .filter(Boolean);
      for (const target of candidates) {
        totalLandings += 1;
        const landed = paintById.get(target) ?? doc.getElementById(target);
        if (!landed || !(landed.tagName === 'linearGradient' || landed.tagName === 'radialGradient')) continue;
        const actualStops = collectStopsFromDom(landed);
        // For the legacy buggy file every group targets the shared "ink"; the
        // expected color is that group's own fragment ink.
        const expected = legacy ? fragment.expectedInkStops : expectedStops;
        const ok = stopsMatch(expected, actualStops);
        if (ok) matchedLandings += 1;
        else crossColor += 1;
        rows.push({ legendIndex: i, target, landingId: landed.getAttribute('id'), ok, actualStops });
      }
    }
  }

  return { ok: crossColor === 0 && totalLandings > 0, totalLandings, matchedLandings, crossColor, rows, paintCount: paintById.size };
}

/**
 * Run all browser checks. Never throws for assertion failures; returns a report.
 * @returns {Promise<{passed:number, failed:number, results:{name:string, ok:boolean, detail?:string}[]}>}
 */
export async function runBrowserChecks() {
  /** @type {{name:string, ok:boolean, detail?:string}[]} */
  const results = [];
  const check = (name, condition, detail = '') => {
    results.push({ name, ok: !!condition, detail: detail === '' ? undefined : String(detail) });
  };

  // --- 32 ---
  const set32 = createLegendSet(32);
  const m32 = mergeLegendFragments(set32.fragments, { name: 'browser-32' });
  const v32 = verifyExportAgainstFragments(m32.svg, set32.fragments, { mode: 'merged' });
  const a32 = auditPrivatePaintRemoval(m32.svg, m32);
  const dom32 = nativeDomAudit(m32.svg, set32.fragments);

  check('浏览器/32：公开定义 32 = 有引用图例 32', m32.totals.publicDefinitionCount === 32 && m32.totals.legendsWithResolvedReferences === 32,
    `defs=${m32.totals.publicDefinitionCount}, legends=${m32.totals.legendsWithResolvedReferences}`);
  check('浏览器/32：移除私有颜料 32', m32.totals.removedPrivateDefinitionCount === 32);
  check('浏览器/32：核心核验 64/64 落点颜色一致', v32.ok && v32.totals.matchedReferenceChecks === 64,
    `${v32.totals.matchedReferenceChecks}/64`);
  check('浏览器/32：私有颜料审计无泄漏', a32.ok && a32.leakedCount === 0);
  check('浏览器/32：原生 DOMParser 解析且 64 个 DOM 落点全部同色', dom32.ok && dom32.matchedLandings === 64,
    `matched=${dom32.matchedLandings}/${dom32.totalLandings}, cross=${dom32.crossColor}`);
  check('浏览器/32：导出 SVG 可被 DOMParser 解析无 parsererror', !m32.svg.includes('parsererror'));

  // --- 45 ---
  const set45 = createLegendSet(45);
  const m45 = mergeLegendFragments(set45.fragments, { name: 'browser-45' });
  const v45 = verifyExportAgainstFragments(m45.svg, set45.fragments, { mode: 'merged' });
  const dom45 = nativeDomAudit(m45.svg, set45.fragments);
  check('浏览器/45：公开定义 45 ≤ 有引用图例 45', m45.totals.publicDefinitionCount === 45 && m45.totals.invariantDefinitionBound);
  check('浏览器/45：核心核验 90/90', v45.ok && v45.totals.matchedReferenceChecks === 90, `${v45.totals.matchedReferenceChecks}/90`);
  check('浏览器/45：原生 DOM 90 个落点全部保持原色', dom45.ok && dom45.matchedLandings === 90,
    `matched=${dom45.matchedLandings}/${dom45.totalLandings}, cross=${dom45.crossColor}`);

  // --- buggy sample reproduction in the browser DOM ---
  const buggy = createBuggyExport(set32);
  const buggyV = verifyExportAgainstFragments(buggy, set32.fragments, { mode: 'legacy' });
  const domBuggy = nativeDomAudit(buggy, set32.fragments, { legacy: true });
  check('故障样例：朴素导出含 64 个颜料定义、超出需求 32', buggyV.totals.paintDefinitionCount === 64 && buggyV.totals.paintDefinitionCount - 32 === 32);
  check('故障样例：核心核验复现 31 个串色图例', buggyV.totals.crossColorLegendCount === 31, `cross=${buggyV.totals.crossColorLegendCount}`);
  check('故障样例：原生 DOM 复现串色（62 个落点颜色错位）', domBuggy.crossColor === 62 && domBuggy.matchedLandings === 2,
    `matched=${domBuggy.matchedLandings}, cross=${domBuggy.crossColor}`);

  // --- boundary ---
  const boundary = createBoundarySet();
  const mb = mergeLegendFragments(boundary.fragments);
  const vb = verifyExportAgainstFragments(mb.svg, boundary.fragments, { mode: 'merged' });
  check('边界：5 个可解析图例 / 5 个公开定义 / 移除 4 个私有颜料',
    mb.totals.legendsWithResolvedReferences === 5 && mb.totals.publicDefinitionCount === 5 && mb.totals.removedPrivateDefinitionCount === 4);
  check('边界：悬空 #ink-missing 被保留并报告', mb.totals.brokenReferenceCount === 1 && vb.totals.unresolvedReferences[0]?.target === 'ink-missing');
  check('边界：B03 style 引用与 B04 双引用落点正确',
    vb.legends[2].referenceChecks[0].exportTarget === 'f2-ink' &&
    vb.legends[3].referenceChecks.every((c) => c.landingId === 'f3-ink'));

  // --- performance in the browser ---
  const perf = createLegendSet(500);
  const t0 = performance.now();
  const mp = mergeLegendFragments(perf.fragments);
  const ms = performance.now() - t0;
  check('性能：浏览器内合并 500 片段 < 1500ms', ms < 1500 && mp.totals.publicDefinitionCount === 500, `${ms.toFixed(1)}ms`);

  const passed = results.filter((r) => r.ok).length;
  return { passed, failed: results.length - passed, total: results.length, results };
}
