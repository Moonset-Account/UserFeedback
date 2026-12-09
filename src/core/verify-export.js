// Independent verification of a produced SVG document.
//
// The merge report describes what the pipeline intended; this module re-parses
// the SERIALIZED export from scratch, builds a document-wide id index with
// browser-like first-definition-wins duplicate semantics, resolves every
// reference landing inside each legend group, and compares the landed gradient
// stops against the original fragment's paint colors. The same routine verifies
// the fixed merge and the defective naive sample (which should fail).

import { parseSvg, walkElements, getAttr } from './svg-parse.js';
import { extractAttributeRefs } from './svg-refs.js';
import { colorsEqual } from './colors.js';
import { PAINT_TAGS } from './legend-merge.js';

function paintStops(gradientEl) {
  return (gradientEl?.children ?? [])
    .filter((c) => c.type === 'element' && c.tag === 'stop')
    .map((s) => ({
      offset: getAttr(s, 'offset') ?? '0',
      color: getAttr(s, 'stop-color') ?? getAttr(s, 'color') ?? '',
      opacity: getAttr(s, 'stop-opacity'),
    }));
}

/** Deep semantic comparison of two stop lists (offset + color + opacity). */
export function stopsMatch(expected, actual) {
  if (!Array.isArray(expected) || !Array.isArray(actual)) return false;
  if (expected.length !== actual.length) return false;
  return expected.every((e, i) => {
    const a = actual[i];
    const offsetOk = String(e.offset ?? '0') === String(a.offset ?? '0');
    const colorOk = colorsEqual(e.color, a.color, e.opacity, a.opacity);
    return offsetOk && colorOk;
  });
}

/** Collect every local/external reference found anywhere under root. */
export function collectAllReferences(root) {
  /** @type {any[]} */
  const refs = [];
  walkElements(root, (el) => {
    for (const attr of el.attrs ?? []) {
      for (const ref of extractAttributeRefs(attr.name, attr.value)) {
        refs.push({ elementTag: el.tag, attr: attr.name, ...ref });
      }
    }
  });
  return refs;
}

/** Collect references inside one legend group subtree (rendered graphics). */
function collectGroupReferences(groupEl) {
  /** @type {any[]} */
  const refs = [];
  walkElements(groupEl, (el) => {
    for (const attr of el.attrs ?? []) {
      for (const ref of extractAttributeRefs(attr.name, attr.value)) {
        refs.push({ elementTag: el.tag, attr: attr.name, ...ref });
      }
    }
  });
  return refs;
}

function buildIdIndex(root) {
  /** @type {Map<string,any>} */
  const idIndex = new Map();
  /** @type {string[]} */
  const duplicateIds = [];
  walkElements(root, (el) => {
    const id = getAttr(el, 'id');
    if (id === undefined) return;
    if (idIndex.has(id)) {
      if (!duplicateIds.includes(id)) duplicateIds.push(id);
    } else {
      idIndex.set(id, el);
    }
  });
  return { idIndex, duplicateIds };
}

/**
 * Verify an export against its source fragments.
 * @param {string} exportSvg serialized SVG to audit
 * @param {{id?:string,svg:string}[]} fragments original source fragments
 * @param {{mode?:'merged'|'legacy'}} [options]
 */
export function verifyExportAgainstFragments(exportSvg, fragments, options = {}) {
  const mode = options.mode ?? 'merged';
  const parsed = parseSvg(exportSvg);
  const root = parsed.root;
  if (!root) {
    return { ok: false, fatal: 'Export is not a parseable SVG document', checks: [], legends: [], totals: {} };
  }

  const { idIndex, duplicateIds } = buildIdIndex(root);
  const paintNodes = [];
  walkElements(root, (el) => {
    if (PAINT_TAGS.has(el.tag)) paintNodes.push(el);
  });
  const groupsByIndex = new Map();
  walkElements(root, (el) => {
    if (el.tag === 'g') {
      const idx = getAttr(el, 'data-legend-index');
      if (idx !== undefined) groupsByIndex.set(Number(idx), el);
    }
  });

  /** @type {any[]} */
  const checks = [];
  /** @type {any[]} */
  const legendResults = [];

  fragments.forEach((fragment, i) => {
    const sourceParsed = parseSvg(fragment.svg ?? '');
    const sourceRoot = sourceParsed.root;
    /** @type {Map<string,any>} */
    const sourcePaints = new Map();
    if (sourceRoot) {
      walkElements(sourceRoot, (el) => {
        if (PAINT_TAGS.has(el.tag)) sourcePaints.set(getAttr(el, 'id'), el);
      });
    }
    const sourceRefs = sourceRoot ? collectGroupReferences(sourceRoot) : [];

    const group = groupsByIndex.get(i);
    const exportRefs = group ? collectGroupReferences(group) : [];

    /** @type {any[]} */
    const refChecks = [];
    const pairCount = Math.max(sourceRefs.length, exportRefs.length);
    for (let r = 0; r < pairCount; r += 1) {
      const expectedRef = sourceRefs[r] ?? null;
      const actualRef = exportRefs[r] ?? null;
      const target = actualRef?.target ?? expectedRef?.target ?? null;
      const landingEl = target ? idIndex.get(target) ?? null : null;
      const landingIsPaint = !!landingEl && PAINT_TAGS.has(landingEl.tag);
      const actualStops = landingIsPaint ? paintStops(landingEl) : [];

      const expectedPaint = expectedRef?.target ? sourcePaints.get(expectedRef.target) ?? null : null;
      const expectedStops = expectedPaint ? paintStops(expectedPaint) : [];

      let colorOk = false;
      let landingOk = landingIsPaint;
      if (expectedPaint && landingIsPaint) {
        colorOk = stopsMatch(expectedStops, actualStops);
      } else if (!expectedPaint && expectedRef && !expectedRef.external) {
        // Source itself had a dangling reference (boundary B06): the export
        // must preserve the same unresolved landing rather than invent one.
        colorOk = false;
        landingOk = !landingEl;
      } else if (expectedRef?.external) {
        colorOk = true;
        landingOk = true;
      }

      let namespacedLandingOk = true;
      let expectedLandingId = null;
      if (mode === 'merged' && expectedRef?.target && expectedPaint) {
        expectedLandingId = `f${i}-${expectedRef.target}`;
        namespacedLandingOk = target === expectedLandingId;
        landingOk = landingOk && namespacedLandingOk;
      }

      const ok = pairCount > 0 && actualRef && landingOk && colorOk && namespacedLandingOk;
      const check = {
        legendIndex: i,
        legendId: fragment.id ?? `legend-${i + 1}`,
        refOrdinal: r,
        elementTag: actualRef?.elementTag ?? expectedRef?.elementTag ?? null,
        attr: actualRef?.attr ?? expectedRef?.attr ?? null,
        sourceTarget: expectedRef?.target ?? null,
        exportTarget: target,
        expectedLandingId,
        landingId: landingEl ? getAttr(landingEl, 'id') : null,
        landingTag: landingEl?.tag ?? null,
        expectedStops,
        actualStops,
        landingOk,
        colorOk,
        namespacedLandingOk,
        ok,
      };
      refChecks.push(check);
      checks.push({
        name: `L${String(i + 1).padStart(2, '0')} #${r + 1} ${check.elementTag?.toLowerCase() ?? '?'}[${check.attr}] -> ${check.exportTarget ?? '(none)'}`,
        ok,
        detail: check,
      });
    }

    const allMatch = refChecks.length > 0 && refChecks.every((c) => c.ok);
    legendResults.push({
      index: i,
      id: fragment.id ?? `legend-${i + 1}`,
      title: fragment.title ?? null,
      sourceReferenceCount: sourceRefs.length,
      exportReferenceCount: exportRefs.length,
      referenceChecks: refChecks,
      allMatch,
    });
  });

  // Document-wide reference resolution (including defs-internal chains).
  const allRefs = collectAllReferences(root);
  const unresolvedReferences = allRefs
    .filter((r) => !r.external && r.target && !idIndex.has(r.target))
    .map((r) => ({ elementTag: r.elementTag, attr: r.attr, target: r.target }));

  const matchedReferenceChecks = checks.filter((c) => c.ok).length;
  const totalReferenceChecks = checks.length;
  const crossColorLegends = legendResults.filter((l) => l.referenceChecks.some((c) => c.colorOk === false)).length;

  return {
    ok: !!root && parsed.errors.length === 0 && checks.every((c) => c.ok),
    parseErrors: parsed.errors,
    mode,
    checks,
    legends: legendResults,
    totals: {
      fragmentCount: fragments.length,
      paintDefinitionCount: paintNodes.length,
      duplicateIds,
      duplicateIdCount: duplicateIds.length,
      totalReferenceChecks,
      matchedReferenceChecks,
      failedReferenceChecks: totalReferenceChecks - matchedReferenceChecks,
      crossColorLegendCount: crossColorLegends,
      unresolvedReferences,
      unresolvedReferenceCount: unresolvedReferences.length,
    },
  };
}

/**
 * Data-minimization audit: every private paint removed by the merge must be
 * absent from the downloaded document under its namespaced id as well.
 * @param {string} exportSvg
 * @param {any} mergeResult result of mergeLegendFragments
 */
export function auditPrivatePaintRemoval(exportSvg, mergeResult) {
  const parsed = parseSvg(exportSvg);
  const { idIndex } = buildIdIndex(parsed.root);
  /** @type {any[]} */
  const checks = [];
  let removedCount = 0;
  let leakedCount = 0;

  for (const legend of mergeResult.legends ?? []) {
    for (const removed of legend.removedPrivateDefinitions ?? []) {
      removedCount += 1;
      const wouldBeId = `f${legend.index}-${removed.oldId}`;
      const leaked = idIndex.has(wouldBeId) || idIndex.has(removed.oldId);
      if (leaked) leakedCount += 1;
      checks.push({
        name: `L${String(legend.index + 1).padStart(2, '0')} 私有颜料 ${removed.oldId} 不出现在下载内容`,
        ok: !leaked,
        detail: { legendIndex: legend.index, oldId: removed.oldId, wouldBeId, leaked },
      });
    }
  }

  const expectedDefs = mergeResult.totals?.publicDefinitionCount ?? 0;
  const actualDefs = [...idIndex.values()].filter((el) => PAINT_TAGS.has(el.tag)).length;
  checks.push({
    name: `公开颜料定义数 ${actualDefs} ≤ 有实际引用图例数 ${mergeResult.totals?.legendsWithResolvedReferences ?? 0}`,
    ok: actualDefs === expectedDefs && actualDefs <= (mergeResult.totals?.legendsWithResolvedReferences ?? 0),
    detail: { actualDefs, expectedDefs, legendsWithReferences: mergeResult.totals?.legendsWithResolvedReferences },
  });

  return {
    ok: checks.every((c) => c.ok),
    checks,
    removedCount,
    leakedCount,
    actualDefinitionCount: actualDefs,
  };
}
