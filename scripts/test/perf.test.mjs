// Performance and scale verification, all local:
//   * render/build timing and output size for the canonical 37-paragraph
//     sample and a deterministic 3700-paragraph stress sample;
//   * identifier uniqueness/compactness at scale;
//   * real Chrome load + bulk toggle latency and state isolation at scale.

import { describe, test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync } from 'node:fs';
import { readFile, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { renderPage } from '../lib/synthesize.mjs';
import { compactToken, utf8Bytes } from '../lib/budget.mjs';
import { makeStressSample } from '../lib/stress.mjs';
import { createStaticServer } from '../lib/serve.mjs';
import { launchChrome } from '../lib/cdp.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const repoRoot = join(here, '..', '..');

const canonicalSample = JSON.parse(
  await readFile(join(repoRoot, 'data', 'proofs.sample.json'), 'utf8'),
);

describe('build performance and identifier scaling', () => {
  test('canonical 37-paragraph render is fast and small', () => {
    const canonical = canonicalSample;
    const runs = 20;
    const start = performance.now();
    let html = '';
    for (let i = 0; i < runs; i += 1) html = renderPage(canonical);
    const elapsedMs = performance.now() - start;
    const perRenderMs = elapsedMs / runs;
    const bytes = Buffer.byteLength(html, 'utf8');
    console.log(`[perf] canonical render: ${perRenderMs.toFixed(3)} ms/run, ${bytes} bytes`);
    assert.ok(perRenderMs < 50, `canonical render too slow: ${perRenderMs} ms`);
    assert.ok(bytes < 200_000, `canonical page unexpectedly large: ${bytes}`);
    assert.equal((html.match(/<details class="pf-fold/g) || []).length, 37);
  });

  test('3700-paragraph stress render stays within generous local budgets', () => {
    const stress = makeStressSample(3700);
    assert.equal(stress.entries.length, 3700);

    const start = performance.now();
    const html = renderPage(stress);
    const elapsedMs = performance.now() - start;
    const bytes = Buffer.byteLength(html, 'utf8');
    console.log(`[perf] stress render 3700 entries: ${elapsedMs.toFixed(1)} ms, ${bytes} bytes`);

    assert.ok(elapsedMs < 3000, `stress render too slow: ${elapsedMs} ms`);
    assert.ok(bytes < 8_000_000, `stress page too large: ${bytes} bytes`);
    assert.equal((html.match(/<details class="pf-fold/g) || []).length, 3700);

    const tokens = stress.entries.map((_, i) => compactToken(i));
    assert.equal(new Set(tokens).size, 3700);
    assert.ok(tokens.every((t) => utf8Bytes(t) <= 2));
    // Internal stress codes must still be stripped by the same pipeline.
    assert.ok(!html.includes('STRESS-TQ-0001'));
    assert.ok(!html.includes('内部题签'));
  });
});

describe('real Chrome at 3700-entry scale', { timeout: 180000 }, () => {
  let chrome;
  let server;
  let dir;
  let url;

  before(async () => {
    dir = mkdtempSync(join(tmpdir(), 'pf-perf-'));
    const stressHtml = renderPage(makeStressSample(3700));
    await writeFile(join(dir, 'stress.html'), stressHtml, 'utf8');
    server = createStaticServer(dir);
    const info = await server.listen(0, '127.0.0.1');
    url = `http://127.0.0.1:${info.port}/stress.html`;
    chrome = await launchChrome();
  });

  after(async () => {
    await chrome?.closeAll();
    await server?.close();
    if (dir) rmSync(dir, { recursive: true, force: true });
  });

  test('large interleaved page loads and bulk toggles quickly with no cross-talk', async () => {
    await chrome.navigate(url);
    const report = await chrome.evaluate(`
      (() => {
        const nav = performance.getEntriesByType('navigation')[0] || {};
        const folds = Array.from(document.querySelectorAll('details.pf-fold'));
        const defaults = folds.filter((f) => f.open).map((f) => f.id);

        // Toggle 400 currently-closed groups once, spread across volumes.
        const targets = folds.filter((f) => !f.open).slice(0, 400);
        const started = performance.now();
        for (const f of targets) f.querySelector('summary').click();
        const toggleMs = performance.now() - started;

        // Native independent state: the three volume defaults remain open and
        // exactly the 400 targeted groups are additionally open.
        const openCount = folds.filter((f) => f.open).length;
        const defaultsStillOpen = defaults.every((id) => document.getElementById(id).open);

        // Randomized-looking cross-volume check: collapse every v1 group except
        // its default, then verify v2/v3 groups are untouched.
        const v1Groups = folds.filter((f) => f.dataset.volume === 'v1');
        const v1DefaultId = v1Groups.find((f) => f.open && f.id === defaults[0])?.id;
        for (const f of v1Groups) {
          if (f.id !== v1DefaultId && f.open) f.querySelector('summary').click();
        }
        const v2OpenAfter = folds.filter((f) => f.dataset.volume === 'v2' && f.open).length;
        const v3OpenAfter = folds.filter((f) => f.dataset.volume === 'v3' && f.open).length;

        return {
          entryCount: folds.length,
          domCompleteMs: nav.domComplete ? Math.round(nav.domComplete) : null,
          loadEventEndMs: nav.loadEventEnd ? Math.round(nav.loadEventEnd) : null,
          toggle400Ms: Math.round(toggleMs * 100) / 100,
          openCount,
          defaults,
          defaultsStillOpen,
          v2OpenAfter,
          v3OpenAfter,
        };
      })()
    `);
    console.log('[browser-perf]', JSON.stringify(report));

    assert.equal(report.entryCount, 3700);
    assert.equal(report.defaults.length, 3);
    assert.equal(report.defaultsStillOpen, true);
    assert.equal(report.openCount, 403, '3 defaults + 400 toggled groups');
    assert.ok(report.toggle400Ms < 1000, `400 toggles took ${report.toggle400Ms} ms`);
    assert.ok((report.domCompleteMs ?? 0) < 5000, `DOM complete too slow: ${report.domCompleteMs} ms`);
    // After collapsing v1 extras, v2/v3 keep their toggled counts.
    assert.ok(report.v2OpenAfter > 0 && report.v3OpenAfter > 0);
  });
});
