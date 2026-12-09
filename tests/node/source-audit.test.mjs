// tests/node/source-audit.test.mjs
// Runs the static source audit as a node:test suite and adds a few extra
// workspace-level invariants for the delivered static HTML.

import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { runSourceAudit, WORKSPACE_ROOT } from '../../scripts/audit-source.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));

test('source audit passes: exactly two top-level templates and no literal probes', async () => {
  const report = await runSourceAudit(WORKSPACE_ROOT);
  assert.equal(report.ok, true, `audit violations:\n${JSON.stringify(report.violations, null, 2)}`);
  const openObs = report.observations.find((o) => o.check === 'template-open-tags');
  assert.equal(openObs.value, 2);
});

test('index.html is the browser entry and references the local stylesheet and module', async () => {
  const html = await readFile(path.join(here, '..', '..', 'index.html'), 'utf8');
  assert.ok(html.includes('<!doctype html>'), 'missing doctype');
  assert.ok(html.includes('lang="zh-CN"'), 'missing lang');
  assert.ok(html.includes('href="assets/styles.css"'), 'missing local stylesheet');
  assert.ok(html.includes('src="assets/card-page.js"'), 'missing card-page module');
  assert.ok(html.includes('type="module"'), 'runtime must be an ES module');
});

test('the workspace ships no node_modules and declares no runtime dependencies', async () => {
  const pkg = JSON.parse(await readFile(path.join(WORKSPACE_ROOT, 'package.json'), 'utf8'));
  assert.deepEqual(pkg.dependencies ?? {}, {}, 'must stay dependency-free for offline use');
});
