// Legend fragment merge pipeline.
//
// The defect described by the task: several independent SVG vector fragments
// each define a local paint gradient with the same id "ink" but different
// stop colors. Concatenating them into one document makes url(#ink) resolve
// to a single (first) definition for every block -> color cross-talk. The
// naive export also keeps paint definitions that no public graphic references
// (the synthetic sample carries one such private paint per legend, producing
// exactly 32 surplus definitions for the 32-legend case).
//
// Correct pipeline:
//   1. Parse every fragment with the dependency-free SVG AST parser.
//   2. Capture each paint's original stop signature.
//   3. Namespace EVERY local id per fragment (f<i>-<oldId>) and rewrite all
//      url(#...) / href="#..." landings to the new ids.
//   4. Compute paint reachability from public (outside <defs>) references,
//      following gradient-to-gradient href chains; drop unreachable paint
//      definitions (private pigments) from the exported document.
//   5. Assemble one grid-layout SVG: one shared <defs> with only the kept,
//      renamed paints and one translated <g data-legend-index> per fragment.
//   6. Return a machine-readable report used by the UI and by the independent
//      re-parse verifier.

import {
  parseSvg,
  serializeNode,
  walkElements,
  findElements,
  getAttr,
  setAttr,
  parseViewBox,
  parseLength,
} from './svg-parse.js';
import { extractAttributeRefs, rewriteAttributeRefs, namespaceId } from './svg-refs.js';
import { stopSignature } from './colors.js';

export const PAINT_TAGS = new Set(['linearGradient', 'radialGradient']);
const HREF_ATTRS = new Set(['href', 'xlink:href']);

/**
 * Grid geometry for the merged legend sheet.
 * @param {number} count
 */
export function computeGridLayout(count, options = {}) {
  const n = Math.max(0, Math.floor(Number(count) || 0));
  if (n === 0) {
    return { columns: 0, rows: 0, width: 480, height: 200, cellWidth: 0, cellHeight: 0, gap: 24, pad: 24, cellPositions: [] };
  }
  const cellWidth = options.cellWidth ?? 260;
  const cellHeight = options.cellHeight ?? 170;
  const gap = options.gap ?? 24;
  const pad = options.pad ?? 24;
  const columns = options.columns ?? Math.max(1, Math.ceil(Math.sqrt(n)));
  const rows = Math.ceil(n / columns);
  const width = pad * 2 + columns * cellWidth + (columns - 1) * gap;
  const height = pad * 2 + rows * cellHeight + (rows - 1) * gap;
  const cellPositions = Array.from({ length: n }, (_, i) => {
    const col = i % columns;
    const row = Math.floor(i / columns);
    return { col, row, x: pad + col * (cellWidth + gap), y: pad + row * (cellHeight + gap) };
  });
  return { columns, rows, width, height, cellWidth, cellHeight, gap, pad, cellPositions };
}

function readStops(gradientEl) {
  return (gradientEl.children ?? [])
    .filter((c) => c.type === 'element' && c.tag === 'stop')
    .map((s) => ({
      offset: getAttr(s, 'offset') ?? '0',
      color: getAttr(s, 'stop-color') ?? getAttr(s, 'color') ?? '',
      opacity: getAttr(s, 'stop-opacity'),
    }));
}

function collectPaintDefs(root) {
  /** @type {any[]} */
  const paints = [];
  walkElements(root, (el) => {
    if (PAINT_TAGS.has(el.tag)) {
      paints.push({
        node: el,
        oldId: getAttr(el, 'id') ?? null,
        tag: el.tag,
        stops: readStops(el),
      });
    }
  });
  return paints;
}

/** Collect references on rendered elements (anything outside a <defs> subtree). */
function collectPublicRefs(root) {
  /** @type {any[]} */
  const refs = [];
  const walk = (node, inDefs) => {
    if (!node || node.type !== 'element') return;
    const nowInDefs = inDefs || node.tag === 'defs';
    if (!nowInDefs) {
      for (const attr of node.attrs ?? []) {
        for (const ref of extractAttributeRefs(attr.name, attr.value)) {
          refs.push({ elementTag: node.tag, attr: attr.name, ...ref });
        }
      }
    }
    for (const child of node.children ?? []) walk(child, nowInDefs);
  };
  walk(root, false);
  return refs;
}

function rewriteAllRefs(root, idMap) {
  let count = 0;
  walkElements(root, (el) => {
    for (const attr of el.attrs ?? []) {
      if (attr.name === 'id') continue;
      if (HREF_ATTRS.has(attr.name) && String(attr.value).trim().startsWith('#')) {
        const oldId = decodeId(attr.value.trim().slice(1));
        const next = idMap.get(oldId);
        if (next !== undefined) {
          attr.value = `#${next}`;
          count += 1;
        }
        continue;
      }
      const result = rewriteAttributeRefs(attr.value, idMap);
      attr.value = result.value;
      count += result.rewritten;
    }
  });
  return count;
}

function decodeId(id) {
  try {
    return decodeURIComponent(id);
  } catch {
    return id;
  }
}

/** Recursively remove node objects in droppedSet from a children array. */
function pruneDroppedNodes(nodes, droppedSet) {
  /** @type {any[]} */
  const out = [];
  for (const node of nodes ?? []) {
    if (node.type === 'element' && droppedSet.has(node)) continue;
    if (node.type === 'element' && Array.isArray(node.children)) {
      node.children = pruneDroppedNodes(node.children, droppedSet);
    }
    out.push(node);
  }
  return out;
}

function intrinsicSize(root) {
  const vb = parseViewBox(getAttr(root, 'viewBox'));
  const w = parseLength(getAttr(root, 'width')) ?? vb?.width ?? 260;
  const h = parseLength(getAttr(root, 'height')) ?? vb?.height ?? 170;
  return { width: w, height: h };
}

/**
 * Merge legend fragments into one minimized, color-safe SVG document.
 * @param {{id?:string,title?:string,svg:string}[]} fragments
 * @param {{columns?:number, gap?:number, pad?:number, name?:string}} [options]
 */
export function mergeLegendFragments(fragments, options = {}) {
  const input = Array.isArray(fragments) ? fragments : [];
  /** @type {any[]} */
  const diagnostics = [];
  /** @type {any[]} */
  const processed = [];
  let maxWidth = 0;
  let maxHeight = 0;

  // Phase 1: parse + plan each fragment independently.
  input.forEach((fragment, i) => {
    const fragmentLabel = fragment?.id ?? fragment?.title ?? `legend-${i + 1}`;
    const parsed = parseSvg(fragment?.svg ?? '');
    if (parsed.errors.length) {
      diagnostics.push({ level: 'warn', code: 'svg-parse-errors', fragmentIndex: i, fragmentId: fragmentLabel, messages: parsed.errors });
    }
    const root = parsed.root;
    if (!root) {
      diagnostics.push({ level: 'error', code: 'invalid-fragment', fragmentIndex: i, fragmentId: fragmentLabel, message: 'Fragment has no root SVG element' });
      processed.push({ i, fragment, root: null, report: null });
      return;
    }

    const size = intrinsicSize(root);
    maxWidth = Math.max(maxWidth, size.width);
    maxHeight = Math.max(maxHeight, size.height);

    const paints = collectPaintDefs(root);
    const paintByOldId = new Map(paints.filter((p) => p.oldId).map((p) => [p.oldId, p]));

    // Namespace every element id within this fragment.
    const idElements = findElements(root, (el) => getAttr(el, 'id') !== undefined);
    /** @type {Map<string,string>} */
    const idMap = new Map();
    const idOccurrence = new Map();
    for (const el of idElements) {
      const oldId = getAttr(el, 'id');
      const seen = idOccurrence.get(oldId) ?? 0;
      idOccurrence.set(oldId, seen + 1);
      const newId = namespaceId(i, oldId, seen > 0 ? seen : null);
      if (!idMap.has(oldId)) idMap.set(oldId, newId);
      setAttr(el, 'id', newId);
      if (seen > 0) {
        diagnostics.push({
          level: 'warn',
          code: 'duplicate-id-within-fragment',
          fragmentIndex: i,
          fragmentId: fragmentLabel,
          oldId,
        });
      }
    }

    const publicRefs = collectPublicRefs(root);

    // Reachability: public references first, then gradient -> gradient hrefs.
    const reachablePaintIds = new Set();
    for (const ref of publicRefs) {
      if (!ref.external && ref.target && paintByOldId.has(ref.target)) {
        reachablePaintIds.add(ref.target);
      }
      if (ref.external) {
        diagnostics.push({
          level: 'warn',
          code: 'external-reference-untouched',
          fragmentIndex: i,
          fragmentId: fragmentLabel,
          ref: ref.externalRef,
        });
      }
    }
    let grew = true;
    while (grew) {
      grew = false;
      for (const paint of paints) {
        if (!paint.oldId || !reachablePaintIds.has(paint.oldId)) continue;
        for (const attr of paint.node.attrs ?? []) {
          for (const ref of extractAttributeRefs(attr.name, attr.value)) {
            if (!ref.external && ref.target && paintByOldId.has(ref.target) && !reachablePaintIds.has(ref.target)) {
              reachablePaintIds.add(ref.target);
              grew = true;
            }
          }
        }
      }
    }

    // Rewrite all landings to the namespaced ids.
    rewriteAllRefs(root, idMap);

    // Classify top-level nodes.
    /** @type {any[]} */
    const defNodes = [];
    for (const child of root.children ?? []) {
      if (child.type === 'element' && child.tag === 'defs') {
        for (const dc of child.children ?? []) {
          if (dc.type === 'element') defNodes.push(dc);
        }
      } else if (child.type === 'element' && PAINT_TAGS.has(child.tag)) {
        defNodes.push(child);
      }
    }
    const bodyNodes = (root.children ?? []).filter(
      (c) => c.type === 'element' && c.tag !== 'defs' && !PAINT_TAGS.has(c.tag),
    );

    const droppedPaints = paints.filter((p) => !reachablePaintIds.has(p.oldId));
    const droppedNodeSet = new Set(droppedPaints.map((p) => p.node));
    const keptDefNodes = pruneDroppedNodes(defNodes, droppedNodeSet);

    // Build the per-reference landing report from the captured pre-rewrite refs.
    const referenceReports = publicRefs.map((ref, refIndex) => {
      const paint = ref.target ? paintByOldId.get(ref.target) : undefined;
      const landing = paint && reachablePaintIds.has(paint.oldId)
        ? {
            oldId: paint.oldId,
            newId: idMap.get(paint.oldId),
            tag: paint.tag,
            stops: paint.stops.map((s) => ({ offset: s.offset, color: s.color, opacity: s.opacity })),
            signature: stopSignature(paint.stops),
          }
        : null;
      return {
        refIndex,
        elementTag: ref.elementTag,
        attr: ref.attr,
        kind: ref.kind,
        raw: ref.raw,
        target: ref.target,
        external: !!ref.external,
        externalRef: ref.externalRef ?? null,
        resolved: !!landing,
        landing,
      };
    });

    const keptDefinitions = paints
      .filter((p) => reachablePaintIds.has(p.oldId))
      .map((p) => ({
        oldId: p.oldId,
        newId: idMap.get(p.oldId),
        tag: p.tag,
        stops: p.stops.map((s) => ({ offset: s.offset, color: s.color, opacity: s.opacity })),
        signature: stopSignature(p.stops),
      }));
    const removedPrivateDefinitions = droppedPaints.map((p) => ({
      oldId: p.oldId,
      tag: p.tag,
      stops: p.stops.map((s) => ({ offset: s.offset, color: s.color, opacity: s.opacity })),
      signature: stopSignature(p.stops),
    }));

    const brokenReferences = referenceReports.filter(
      (r) => !r.external && r.target && !idMap.has(r.target),
    );
    const hasResolvedPaintRef = referenceReports.some((r) => r.resolved);
    let status;
    if (brokenReferences.length > 0) status = 'broken-reference';
    else if (hasResolvedPaintRef) status = 'ok';
    else if (referenceReports.length === 0) status = 'no-references';
    else status = 'no-paint-reference';

    processed.push({
      i,
      fragment,
      root,
      size,
      bodyNodes,
      keptDefNodes,
      report: {
        index: i,
        id: fragment?.id ?? null,
        title: fragment?.title ?? null,
        intrinsic: size,
        status,
        publicReferenceCount: referenceReports.length,
        resolvedReferenceCount: referenceReports.filter((r) => r.resolved).length,
        brokenReferenceCount: brokenReferences.length,
        publicReferences: referenceReports,
        keptDefinitions,
        removedPrivateDefinitions,
      },
    });
  });

  // Phase 2: layout + assembly.
  const cellWidth = options.cellWidth ?? (maxWidth > 0 ? maxWidth : 260);
  const cellHeight = options.cellHeight ?? (maxHeight > 0 ? maxHeight : 170);
  const layout = computeGridLayout(input.length, {
    cellWidth,
    cellHeight,
    gap: options.gap ?? 24,
    pad: options.pad ?? 24,
    columns: options.columns,
  });

  /** @type {any[]} */
  const mergedDefChildren = [];
  /** @type {any[]} */
  const groups = [];

  for (const item of processed) {
    if (!item.root) continue;
    const pos = layout.cellPositions[item.i] ?? { x: 24, y: 24 };
    mergedDefChildren.push(...item.keptDefNodes);
    const groupAttrs = [
      { name: 'class', value: 'legend-cell' },
      { name: 'data-legend-index', value: String(item.i) },
      { name: 'data-legend-id', value: item.fragment?.id ?? `legend-${item.i + 1}` },
      { name: 'transform', value: `translate(${pos.x} ${pos.y})` },
    ];
    const groupChildren = [...item.bodyNodes];
    if (item.fragment?.title) {
      groupChildren.unshift({ type: 'element', tag: 'title', attrs: [], children: [{ type: 'text', value: item.fragment.title }] });
    }
    groups.push({ type: 'element', tag: 'g', attrs: groupAttrs, children: groupChildren });
  }

  const documentNode = {
    type: 'element',
    tag: 'svg',
    attrs: [
      { name: 'xmlns', value: 'http://www.w3.org/2000/svg' },
      { name: 'xmlns:xlink', value: 'http://www.w3.org/1999/xlink' },
      { name: 'viewBox', value: `0 0 ${layout.width} ${layout.height}` },
      { name: 'width', value: String(layout.width) },
      { name: 'height', value: String(layout.height) },
      { name: 'role', value: 'img' },
      { name: 'aria-label', value: options.name ?? 'Merged legend sheet with namespaced local paints' },
    ],
    children: [
      { type: 'element', tag: 'defs', attrs: [], children: mergedDefChildren },
      ...groups,
    ],
  };

  const svg = serializeNode(documentNode);
  const legends = processed.filter((p) => p.report).map((p) => p.report);

  const totals = {
    fragmentCount: input.length,
    legendCountWithAnyPublicReference: legends.filter((r) => r.publicReferenceCount > 0).length,
    legendsWithResolvedReferences: legends.filter((r) => r.resolvedReferenceCount > 0).length,
    publicDefinitionCount: legends.reduce((n, r) => n + r.keptDefinitions.length, 0),
    removedPrivateDefinitionCount: legends.reduce((n, r) => n + r.removedPrivateDefinitions.length, 0),
    totalPublicReferences: legends.reduce((n, r) => n + r.publicReferenceCount, 0),
    resolvedReferences: legends.reduce((n, r) => n + r.resolvedReferenceCount, 0),
    brokenReferenceCount: legends.reduce((n, r) => n + r.brokenReferenceCount, 0),
  };
  totals.invariantDefinitionBound =
    totals.publicDefinitionCount <= totals.legendsWithResolvedReferences;

  return {
    svg,
    layout,
    name: options.name ?? 'merged-legends',
    totals,
    legends,
    diagnostics,
  };
}
