// Public-HTML synthesizer for the synthetic proof volumes.
//
// Contract implemented here (see README.md for the clause-by-clause map):
//   1. Entries of two or three volumes are interleaved in one page by a
//      deterministic round-robin over volume order.
//   2. Every folding group is a native <details> WITHOUT a `name` attribute:
//      per-element open state is independent by platform semantics, so
//      expanding a group in volume 2 can never collapse a group in volume 1
//      (the same-name exclusive-accordion collision of the legacy page).
//   3. Each volume keeps exactly one declared default-open paragraph
//      (`defaultOpen: true` -> the `open` attribute).
//   4. Native heading markup (including <em>/<strong> emphasis) and the
//      approved body markup are extracted through the allowlist encoder and
//      preserved.
//   5. Internal 题签 tickets and 旁批 marginalia live only in the source
//      fragments and are never rendered; the emitted file contains no trace
//      of their codes or nodes.
//   6. Group identifiers are compact single-byte tokens assigned in display
//      order (37 tokens = 37 UTF-8 bytes for the canonical sample), replacing
//      the 1554-byte volume-name-bearing legacy ids.

import { compactToken, measureIdentifiers } from './budget.mjs';
import {
  escapeHtml,
  extractBodyHtml,
  extractHeadingHtml,
} from './sanitize.mjs';

/**
 * Round-robin interleave: round r emits entry r (volume-local seq order)
 * from every volume that still has one. With counts 12/13/12 the canonical
 * order is v1,v2,v3 repeated 12 times followed by the extra v2 entry.
 */
export function interleaveEntries(entries, volumeKeys) {
  const byVolume = new Map(volumeKeys.map((key) => [key, []]));
  for (const entry of entries) {
    const list = byVolume.get(entry.volumeKey);
    if (!list) {
      throw new Error(`Entry references unknown volumeKey: ${entry.volumeKey}`);
    }
    list.push(entry);
  }
  for (const list of byVolume.values()) {
    list.sort((a, b) => a.seq - b.seq);
  }

  const ordered = [];
  let round = 0;
  let hasAny = true;
  while (hasAny) {
    hasAny = false;
    for (const key of volumeKeys) {
      const list = byVolume.get(key);
      if (round < list.length) {
        ordered.push(list[round]);
        hasAny = true;
      }
    }
    round += 1;
  }
  return ordered;
}

export function volumeNameOf(sample, volumeKey) {
  const volume = sample.volumes.find((v) => v.key === volumeKey);
  if (!volume) throw new Error(`Unknown volumeKey: ${volumeKey}`);
  return volume.name;
}

const STYLES = `
:root {
  --paper: #f7f3ea;
  --sheet: #fffdf7;
  --ink: #26221c;
  --ink-soft: #5c5347;
  --line: #e3dacd;
  --accent: #8a4b2a;
  --v1: #2f5d8a;
  --v2: #1f7a63;
  --v3: #9a6a12;
  --radius: 10px;
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body {
  margin: 0;
  background: var(--paper);
  color: var(--ink);
  font-family: "Songti SC", "Noto Serif CJK SC", "Source Han Serif SC",
    "SimSun", Georgia, "Times New Roman", serif;
  line-height: 1.75;
}
.page {
  max-width: 980px;
  margin: 0 auto;
  padding: 32px 20px 64px;
}
.page-header {
  border-bottom: 3px double var(--line);
  padding-bottom: 20px;
  margin-bottom: 18px;
}
.page-header h1 {
  margin: 0 0 8px;
  font-size: 1.7rem;
  letter-spacing: 0.04em;
}
.page-header .subtitle {
  margin: 0;
  color: var(--ink-soft);
  font-size: 0.95rem;
}
.toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  margin: 16px 0 8px;
}
.toolbar button {
  font: inherit;
  font-size: 0.88rem;
  padding: 7px 14px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--sheet);
  color: var(--ink);
  cursor: pointer;
}
.toolbar button:hover { border-color: var(--accent); color: var(--accent); }
.toolbar button:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}
.legend {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 0 0 22px;
  padding: 0;
  list-style: none;
}
.legend li {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 0.85rem;
  color: var(--ink-soft);
  border: 1px solid var(--line);
  background: var(--sheet);
  border-radius: 999px;
  padding: 3px 12px;
}
.legend .dot { width: 10px; height: 10px; border-radius: 50%; display: inline-block; }
.dot--v1 { background: var(--v1); }
.dot--v2 { background: var(--v2); }
.dot--v3 { background: var(--v3); }
.proof-page { display: flex; flex-direction: column; gap: 14px; }
.pf-fold {
  background: var(--sheet);
  border: 1px solid var(--line);
  border-left: 5px solid var(--vol, var(--accent));
  border-radius: var(--radius);
  box-shadow: 0 1px 2px rgba(60, 45, 20, 0.05);
  overflow: hidden;
}
.pf-fold--v1 { --vol: var(--v1); }
.pf-fold--v2 { --vol: var(--v2); }
.pf-fold--v3 { --vol: var(--v3); }
.pf-summary {
  display: flex;
  align-items: baseline;
  gap: 12px;
  padding: 14px 18px;
  cursor: pointer;
  list-style: none;
  user-select: none;
}
.pf-summary::-webkit-details-marker { display: none; }
.pf-summary::after {
  content: "\\FF0B";
  margin-left: auto;
  flex: none;
  width: 1.6em;
  height: 1.6em;
  line-height: 1.55em;
  text-align: center;
  border: 1px solid var(--line);
  border-radius: 50%;
  color: var(--vol, var(--accent));
  font-size: 0.95rem;
  font-family: system-ui, sans-serif;
}
.pf-fold[open] .pf-summary::after { content: "\\2212"; }
.pf-summary:focus-visible { outline: 2px solid var(--vol, var(--accent)); outline-offset: -2px; }
.pf-chip {
  flex: none;
  font-size: 0.78rem;
  font-weight: 700;
  letter-spacing: 0.08em;
  color: #fff;
  background: var(--vol, var(--accent));
  border-radius: 4px;
  padding: 2px 8px;
  transform: translateY(-1px);
}
.pf-title {
  margin: 0;
  flex: 1 1 auto;
  font-size: 1.12rem;
  line-height: 1.5;
  font-weight: 700;
}
.pf-title em,
.pf-body em {
  font-style: normal;
  font-weight: 800;
  color: var(--vol, var(--accent));
  border-bottom: 2px solid color-mix(in srgb, var(--vol, var(--accent)) 35%, transparent);
  padding-bottom: 1px;
}
.pf-body {
  padding: 2px 22px 18px 52px;
  border-top: 1px dashed var(--line);
}
/* Explicit disclosure contract: keep the body hidden unless the native
   disclosure element is open. Native details already do this via UA styling,
   but the author rule makes the visual state guaranteed across embedded or
   odd headless runtimes while leaving the open property as source of truth. */
.pf-fold:not([open]) > .pf-body { display: none; }
.pf-body p { margin: 12px 0; }
.pf-body p:first-child { margin-top: 14px; }
.page-footer {
  margin-top: 34px;
  padding-top: 16px;
  border-top: 1px solid var(--line);
  color: var(--ink-soft);
  font-size: 0.85rem;
}
@media (max-width: 640px) {
  .page { padding: 22px 12px 48px; }
  .page-header h1 { font-size: 1.35rem; }
  .pf-summary { padding: 12px 14px; gap: 8px; flex-wrap: wrap; }
  .pf-title { font-size: 1.02rem; flex-basis: 100%; order: 3; }
  .pf-summary::after { order: 2; }
  .pf-body { padding: 2px 16px 14px; }
}
@media (prefers-reduced-motion: reduce) {
  * { transition: none !important; animation: none !important; }
}
`;

const TOOLBAR_SCRIPT = `
(function () {
  document.addEventListener('click', function (event) {
    var button = event.target.closest ? event.target.closest('[data-fold-action]') : null;
    if (!button) return;
    var shouldOpen = button.getAttribute('data-fold-action') === 'expand';
    var groups = document.querySelectorAll('details.pf-fold');
    for (var i = 0; i < groups.length; i += 1) {
      groups[i].open = shouldOpen;
    }
  });
})();
`;

function renderGroup(entry, token, sample) {
  const volume = sample.volumes.find((v) => v.key === entry.volumeKey);
  if (!volume) throw new Error(`Unknown volumeKey: ${entry.volumeKey}`);

  const heading = extractHeadingHtml(entry.fragmentHtml);
  const body = extractBodyHtml(entry.fragmentHtml);
  const openAttr = entry.defaultOpen ? ' open' : '';
  const sameNameAttr = entry.sameName
    ? ` data-same-name="${escapeHtml(entry.sameName)}"`
    : '';

  return [
    `    <details class="pf-fold pf-fold--${entry.volumeKey}" id="${token}"`,
    `      data-volume="${entry.volumeKey}"`,
    `      data-volume-name="${escapeHtml(volume.name)}"${sameNameAttr}${openAttr}>`,
    `      <summary class="pf-summary">`,
    `        <span class="pf-chip pf-chip--${entry.volumeKey}">${escapeHtml(volume.name)}</span>`,
    `        <h3 class="pf-title">${heading}</h3>`,
    `      </summary>`,
    `      <div class="pf-body">${body}</div>`,
    `    </details>`,
  ].join('\n');
}

/**
 * Render the complete public HTML document for a synthetic sample.
 * Pure function: same input -> same bytes.
 */
export function renderPage(sample) {
  if (!sample || !Array.isArray(sample.volumes) || !Array.isArray(sample.entries)) {
    throw new Error('renderPage: sample must have volumes[] and entries[]');
  }
  const volumeKeys = sample.volumes.map((v) => v.key);
  const ordered = interleaveEntries(sample.entries, volumeKeys);

  const budget = measureIdentifiers(ordered, (key) => volumeNameOf(sample, key));
  if (budget.count !== ordered.length) {
    throw new Error('identifier measure count mismatch');
  }

  const groups = ordered
    .map((entry, index) => renderGroup(entry, compactToken(index), sample))
    .join('\n');

  const legend = sample.volumes
    .map(
      (v) =>
        `        <li><span class="dot dot--${v.key}" aria-hidden="true"></span>${escapeHtml(v.name)} · ${escapeHtml(
          v.title,
        )}</li>`,
    )
    .join('\n');

  const title = escapeHtml(sample.meta?.title ?? '校样公开合订本');
  const subtitle = escapeHtml(
    sample.meta?.subtitle ??
      '多卷校样同页交错排印；每卷保留各自的默认展开段，各组开合互不牵连。',
  );
  const footerNote = escapeHtml(
    sample.meta?.footerNote ??
      '本文件由随题合成的校样源稿本地生成：源稿中夹在标题与正文之间的内部签条、边批及其编号均未进入公开文件；全部人名、书名与编号均为合成虚构。',
  );

  return `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>${title}</title>
  <style>${STYLES}
  </style>
</head>
<body>
  <div class="page">
    <header class="page-header">
      <h1>${title}</h1>
      <p class="subtitle">${subtitle}</p>
    </header>

    <nav class="toolbar" aria-label="折叠组操作">
      <button type="button" data-fold-action="expand">全部展开</button>
      <button type="button" data-fold-action="collapse">全部收起</button>
      <span aria-live="polite" style="color:var(--ink-soft);font-size:0.85rem;">
        共 ${ordered.length} 段 · ${sample.volumes.length} 卷交错同页
      </span>
    </nav>

    <ul class="legend">
${legend}
    </ul>

    <main class="proof-page" aria-label="校样条目">
${groups}
    </main>

    <footer class="page-footer">
      <p>${footerNote}</p>
    </footer>
  </div>
  <script>${TOOLBAR_SCRIPT}
  </script>
</body>
</html>
`;
}

/** Convenience: the ordered display list plus measured identifier accounting. */
export function buildDisplayPlan(sample) {
  const volumeKeys = sample.volumes.map((v) => v.key);
  const ordered = interleaveEntries(sample.entries, volumeKeys);
  const budget = measureIdentifiers(ordered, (key) => volumeNameOf(sample, key));
  return { ordered, budget };
}
