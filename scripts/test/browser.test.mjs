// Real-browser verification via the installed Google Chrome driven over CDP
// (zero npm dependencies). Serves the generated site/ over 127.0.0.1 and
// exercises the exact defect from the brief: expanding a volume-2 group must
// not collapse the paragraph volume 1 is reading. Also drives a small legacy
// shared-name fixture to prove the scenario is discriminating.

import { describe, test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { createStaticServer } from '../lib/serve.mjs';
import { launchChrome } from '../lib/cdp.mjs';
import { renderPage, buildDisplayPlan } from '../lib/synthesize.mjs';
import { compactToken } from '../lib/budget.mjs';
import { extractHeadingHtml, extractBodyHtml } from '../lib/sanitize.mjs';
import { readFile } from 'node:fs/promises';

const here = dirname(fileURLToPath(import.meta.url));
const repoRoot = join(here, '..', '..');

const SCENARIO_PAGE = `
(() => {
  const M = __MANIFEST__;
  const checks = [];
  const check = (name, condition, detail) =>
    checks.push({ name, ok: Boolean(condition), detail: detail === undefined ? null : detail });
  const byId = (id) => document.getElementById(id);
  const summaryOf = (id) => byId(id).querySelector('summary');
  const bodyRect = (id) => byId(id).querySelector('.pf-body').getBoundingClientRect();

  const folds = Array.from(document.querySelectorAll('details.pf-fold'));
  check('37 fold groups in DOM', folds.length === 37, folds.length);
  const ids = folds.map((f) => f.id);
  check('ids unique', new Set(ids).size === ids.length);
  check('compact id payload is 37 bytes',
    new TextEncoder().encode(ids.join('')).length === 37,
    new TextEncoder().encode(ids.join('')).length);
  check('DOM volume order matches interleaving plan',
    JSON.stringify(folds.map((f) => f.dataset.volume)) === JSON.stringify(M.expectedVolumeOrder));

  const initiallyOpen = folds.filter((f) => f.open).map((f) => f.id).sort();
  check('only the three volume defaults are open initially',
    JSON.stringify(initiallyOpen) === JSON.stringify([M.tokens.v1Default, M.tokens.v2Default, M.tokens.v3Default].sort()),
    initiallyOpen);
  check('v1 default body has layout height when open', bodyRect(M.tokens.v1Default).height > 0);
  check('closed group body has zero layout height', bodyRect(M.tokens.v1Other).height === 0);

  // --- The headline defect: expand a V2 heading while V1 is being read ---
  summaryOf(M.tokens.v2Other).click();
  check('v2 other group opens after click', byId(M.tokens.v2Other).open === true);
  check('v2 default stays open', byId(M.tokens.v2Default).open === true);
  check('v3 default stays open', byId(M.tokens.v3Default).open === true);
  check('BUG FIX: v1 reading paragraph stays open when v2 expands',
    byId(M.tokens.v1Default).open === true,
    { v1: byId(M.tokens.v1Default).open, v2Other: byId(M.tokens.v2Other).open });
  check('opened v2 body now has layout height', bodyRect(M.tokens.v2Other).height > 0);

  // Expand a V1 group too; nothing else may collapse.
  summaryOf(M.tokens.v1Other).click();
  check('v1 other group opens', byId(M.tokens.v1Other).open === true);
  check('v2 other remains open after v1 expansion', byId(M.tokens.v2Other).open === true);
  check('v1 default remains open', byId(M.tokens.v1Default).open === true);

  // Collapse and reopen the V1 default explicitly.
  summaryOf(M.tokens.v1Default).click();
  check('v1 default collapses on its own summary click', byId(M.tokens.v1Default).open === false);
  check('other groups unaffected by collapsing v1 default',
    byId(M.tokens.v1Other).open && byId(M.tokens.v2Other).open && byId(M.tokens.v2Default).open);
  summaryOf(M.tokens.v1Default).click();
  check('v1 default reopens', byId(M.tokens.v1Default).open === true);

  // --- Same-name groups across volumes are unrelated ---
  check('same-name pair starts closed',
    byId(M.tokens.fanliV1).open === false && byId(M.tokens.fanliV2).open === false);
  summaryOf(M.tokens.fanliV2).click();
  check('opening v2 same-name group leaves v1 same-name closed',
    byId(M.tokens.fanliV2).open === true && byId(M.tokens.fanliV1).open === false);
  summaryOf(M.tokens.fanliV1).click();
  check('both same-name groups can be open simultaneously',
    byId(M.tokens.fanliV1).open === true && byId(M.tokens.fanliV2).open === true);
  summaryOf(M.tokens.fanliV1).click();
  summaryOf(M.tokens.fanliV2).click();
  check('same-name pair collapses independently',
    byId(M.tokens.fanliV1).open === false && byId(M.tokens.fanliV2).open === false);

  // --- Content preservation in the live DOM ---
  check('v1 heading emphasis text',
    byId(M.tokens.v1Default).querySelector('.pf-title em').textContent === '初校',
    byId(M.tokens.v1Default).querySelector('.pf-title em').textContent);
  check('v1 same-name heading emphasis',
    byId(M.tokens.fanliV1).querySelector('.pf-title em').textContent === '校字三则');
  check('v2 same-name heading emphasis',
    byId(M.tokens.fanliV2).querySelector('.pf-title em').textContent === '通例五条');
  const expectedEm = M.expectedEmCount;
  check('live <em> count equals source emphasis count',
    document.querySelectorAll('details.pf-fold em').length === expectedEm,
    document.querySelectorAll('details.pf-fold em').length);

  const renderedSource = document.documentElement.outerHTML;
  const leaked = M.secretProbes.filter((needle) => renderedSource.includes(needle));
  check('no internal tickets/marginalia in rendered DOM', leaked.length === 0, leaked);
  check('no internal annotation nodes in DOM',
    document.querySelectorAll('.internal-ticket,.margin-note,[data-ticket],[data-note],aside').length === 0);
  check('no external resource references in DOM',
    document.querySelectorAll('[src],[href]').length === 0,
    document.querySelectorAll('[src],[href]').length);

  // --- Toolbar bulk actions (progressive enhancement) ---
  document.querySelector('[data-fold-action="collapse"]').click();
  check('toolbar collapse-all closes every group', folds.every((f) => f.open === false));
  document.querySelector('[data-fold-action="expand"]').click();
  check('toolbar expand-all opens every group', folds.every((f) => f.open === true));

  return { ok: checks.every((c) => c.ok), checks };
})();
`;

const REPRO_HTML = `<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>legacy shared-name repro</title></head>
<body>
  <details class="bug-fold" name="pf-shared" id="bug-v1" open>
    <summary>卷一正在读的正文（同名互斥组）</summary>
    <div>卷一正文：旧合成稿中与卷二共用组名。</div>
  </details>
  <details class="bug-fold" name="pf-shared" id="bug-v2">
    <summary>卷二展开的一个标题（同名互斥组）</summary>
    <div>卷二正文。</div>
  </details>
  <script>
    // Classic buggy synthesizer behavior: one shared exclusive accordion
    // controller for every same-named group across all volumes.
    document.querySelectorAll('details.bug-fold').forEach(function (d) {
      d.addEventListener('toggle', function () {
        if (!d.open) return;
        document.querySelectorAll('details.bug-fold').forEach(function (other) {
          if (other !== d) other.open = false;
        });
      });
    });
  </script>
</body></html>
`;

describe('real Chrome: public proof page', { timeout: 120000 }, () => {
  let siteServer;
  let reproServer;
  let reproDir;
  let chrome;
  let manifest;

  before(async () => {
    const sample = JSON.parse(await readFile(join(repoRoot, 'data', 'proofs.sample.json'), 'utf8'));
    const plan = buildDisplayPlan(sample);
    const tokenAt = (volumeKey, seq) => {
      const index = plan.ordered.findIndex((e) => e.volumeKey === volumeKey && e.seq === seq);
      return compactToken(index);
    };
    const expectedEmCount = sample.entries.reduce((sum, e) => {
      const publicRegion = extractHeadingHtml(e.fragmentHtml) + extractBodyHtml(e.fragmentHtml);
      return sum + (publicRegion.match(/<em>/g) || []).length;
    }, 0);
    const rawSource = await readFile(join(repoRoot, 'data', 'proofs.sample.json'), 'utf8');
    const secretProbes = [
      '题签', '旁批', 'internal-ticket', 'margin-note', 'data-ticket', 'data-note', 'QX-',
      ...[...rawSource.matchAll(/TQ-2026-\d{3}/g)].map((m) => m[0]),
      ...[...rawSource.matchAll(/PN-2026-\d{3}/g)].map((m) => m[0]),
    ];
    manifest = {
      expectedVolumeOrder: plan.ordered.map((e) => e.volumeKey),
      expectedEmCount,
      secretProbes,
      tokens: {
        v1Default: tokenAt('v1', 1),
        v2Default: tokenAt('v2', 1),
        v3Default: tokenAt('v3', 1),
        v1Other: tokenAt('v1', 2),
        v2Other: tokenAt('v2', 2),
        fanliV1: tokenAt('v1', 4),
        fanliV2: tokenAt('v2', 6),
      },
    };

    siteServer = createStaticServer(join(repoRoot, 'site'));
    const siteInfo = await siteServer.listen(0, '127.0.0.1');

    reproDir = mkdtempSync(join(tmpdir(), 'pf-repro-'));
    writeFileSync(join(reproDir, 'repro.html'), REPRO_HTML, 'utf8');
    reproServer = createStaticServer(reproDir);
    const reproInfo = await reproServer.listen(0, '127.0.0.1');
    manifest.siteUrl = `http://127.0.0.1:${siteInfo.port}/index.html`;
    manifest.reproUrl = `http://127.0.0.1:${reproInfo.port}/repro.html`;

    chrome = await launchChrome();
    console.log(`[browser] Chrome ${chrome.browserVersion} on CDP; serving ${manifest.siteUrl}`);
  });

  after(async () => {
    await chrome?.closeAll();
    await siteServer?.close();
    await reproServer?.close();
    if (reproDir) rmSync(reproDir, { recursive: true, force: true });
  });

  test('cross-volume independence, defaults, emphasis and minimization in Chrome', async () => {
    await chrome.navigate(manifest.siteUrl);
    const expression = SCENARIO_PAGE.replace('__MANIFEST__', () => JSON.stringify(manifest));
    const report = await chrome.evaluate(expression);
    const failures = report.checks.filter((c) => !c.ok);
    if (failures.length) {
      for (const failure of failures) {
        console.error(`[browser-check FAIL] ${failure.name}`, JSON.stringify(failure.detail));
      }
    }
    assert.ok(report.ok, `${failures.length} browser check(s) failed`);
  });

  test('legacy shared-name fixture reproduces the cross-volume collapse (test discrimination)', async () => {
    await chrome.navigate(manifest.reproUrl);
    const result = await chrome.evaluate(`
      (() => {
        const v1 = document.getElementById('bug-v1');
        const v2 = document.getElementById('bug-v2');
        const before = { v1Open: v1.open, v2Open: v2.open, name: v1.getAttribute('name') };
        v2.querySelector('summary').click();
        return { before, after: { v1Open: v1.open, v2Open: v2.open } };
      })()
    `);
    assert.equal(result.before.v1Open, true);
    assert.equal(result.before.name, 'pf-shared');
    assert.equal(result.after.v2Open, true);
    assert.equal(result.after.v1Open, false, 'the buggy shared-name page must collapse v1 when v2 opens');
  });
});
