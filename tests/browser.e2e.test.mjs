/**
 * tests/browser.e2e.test.mjs — runs the real headless-Chrome browser suite
 * (tests/browser-tests.html) from the Node test runner. This is the "real
 * browser" leg of `npm test`: it launches Chrome, serves the workspace over
 * localhost, and asserts the extracted report has zero failures and that the
 * synthesis readback budget was zero bytes.
 */

import { test } from 'node:test';
import assert from 'node:assert/strict';

import { runBrowserSuite } from '../tools/browser-harness.mjs';

test('headless Chrome browser suite: all pixel / drag / budget / perf checks pass', { timeout: 240_000 }, async () => {
  const { report } = await runBrowserSuite({ log: () => {} });
  assert.ok(report, 'browser report missing');
  assert.equal(report.summary.failed, 0, () => {
    const failures = (report.tests ?? []).filter((t) => !t.ok);
    return `Browser suite had ${report.summary.failed} failure(s):\n${failures
      .map((t) => `- ${t.name}: ${String(t.detail).split('\n')[0]}`)
      .join('\n')}`;
  });
  assert.ok(report.summary.passed >= 25, `expected at least 25 browser tests, got ${report.summary.passed}`);
  assert.ok(report.readbackBudget, 'readback budget section missing');
  assert.equal(report.readbackBudget.synthesisCalls, 0, 'synthesis performed getImageData/readPixels calls');
  assert.equal(report.readbackBudget.synthesisBytes, 0, 'synthesis read back non-zero pixel bytes');
  assert.ok(report.readbackBudget.downstreamBytes > 0, 'downstream sampler must read real output bytes');
  const perfRenders = (report.performance ?? []).filter((p) => p.kind === 'render');
  assert.ok(perfRenders.some((p) => p.width === 37 && p.height === 17), '37×17 perf row missing');
  assert.ok(perfRenders.some((p) => p.width >= 1920), 'larger-frame perf row missing');
});
