// tests/node/browser-cdp.test.mjs
// ---------------------------------------------------------------------------
// Runs the real Chrome/CDP browser matrix as part of `node --test`.
// The driver auto-starts scripts/serve.mjs on 127.0.0.1:8123 when needed and
// drives tests/verify.html in the installed headless Chrome. This file exists so
// the browser verification is reachable through the standard test command in
// environments where invoking scripts directly is restricted.
// ---------------------------------------------------------------------------

import test from 'node:test';
import assert from 'node:assert/strict';

import { runBrowserTests } from '../../scripts/run-browser-tests.mjs';

test('real Chrome browser matrix passes: 24..37 matrix, boundaries, lazy layers, version mapping, template reuse, serialization', {
  timeout: 240_000,
}, async () => {
  const result = await runBrowserTests();
  if (!result.ok) {
    const failed = (result.report?.results ?? []).filter((r) => !r.pass);
    const summary = failed.map((r) => `FAIL ${r.name}: ${r.detail}`).join('\n');
    assert.fail(`浏览器核验未全部通过（${result.report?.failed ?? '?'} 失败）：\n${summary}`);
  }
  assert.equal(result.report.total, result.report.passed);
  assert.ok(result.report.total >= 12, `expected the full check set, got ${result.report.total}`);
});
