/**
 * tools/run-browser-tests.mjs — CLI wrapper around tools/browser-harness.mjs.
 * Prints the per-test summary and exits non-zero when the browser suite fails.
 * Also used by `npm run test:browser` and tools/verify.sh.
 */

import { runBrowserSuite } from './browser-harness.mjs';

function truncate(s, n = 220) {
  const text = String(s ?? '');
  return text.length > n ? `${text.slice(0, n)}…` : text;
}

runBrowserSuite({ log: (line) => console.log(line) })
  .then(({ report, reportPath }) => {
    console.log('\n' + '—'.repeat(78));
    for (const t of report.tests ?? []) {
      console.log(`${t.ok ? 'PASS' : 'FAIL'}  ${t.name}  (${t.ms} ms)`);
      if (t.detail) console.log(`       ${truncate(t.detail.replace(/\n/g, ' | '), 400)}`);
    }
    console.log('—'.repeat(78));
    if (report.readbackBudget) {
      const rb = report.readbackBudget;
      console.log(`Readback budget: synthesis ${rb.synthesisCalls} calls / ${rb.synthesisBytes} B (budget ${rb.budgetBytes} B)`);
      console.log(`Downstream sampling: ${rb.downstreamCalls} calls / ${rb.downstreamBytes} B`);
    }
    if (Array.isArray(report.performance) && report.performance.length) {
      console.log('\nPerformance:');
      for (const p of report.performance) {
        if (p.kind === 'render') {
          console.log(`  render ${p.width}×${p.height} x${p.rounds}: avg ${p.avgRenderMs} ms/round (batch ${p.batchMs} ms), median ${p.medianMs}, p95 ${p.p95Ms}, max ${p.maxMs}; downstream sample ${p.downstreamSampleMs} ms / ${p.sampledBytes} B`);
        } else {
          console.log(`  verify ${p.width}×${p.height}: ${p.pixels} px in ${p.verifyMs} ms, sampled ${p.sampledBytes} B, alpha [${p.alphaMin},${p.alphaMax}]`);
        }
      }
    }
    console.log('\nUser agent:', report.userAgent);
    console.log(`Full report: ${reportPath}`);
    console.log(`\nSummary: ${report.summary.passed}/${report.summary.total} passed, ${report.summary.failed} failed`);
    process.exit(report.summary.failed === 0 ? 0 : 1);
  })
  .catch((err) => {
    console.error('Browser test runner failed:', err.message || err);
    process.exit(2);
  });
