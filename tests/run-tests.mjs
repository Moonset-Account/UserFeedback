// tests/run-tests.mjs
// Zero-dependency Node test entry:  node tests/run-tests.mjs
// Works on Node 16+ (ESM, global TextEncoder/TextDecoder).
import { createHarness } from './harness.js';
import { registerCoreTests } from './core.tests.mjs';

const harness = createHarness();
registerCoreTests(harness);

const summary = await harness.run();

for (const r of summary.results) {
  const mark = r.ok ? 'PASS' : 'FAIL';
  const ms = r.ms !== undefined ? ` (${r.ms}ms)` : '';
  console.log(`${mark}  ${r.name}${ms}`);
  if (!r.ok) {
    console.log(`       ${r.error}`);
    if (r.stack) {
      console.log(r.stack.split('\n').slice(1, 4).map((l) => '       ' + l.trim()).join('\n'));
    }
  }
}

console.log('\n' + '='.repeat(72));
console.log(`Tests: ${summary.total} | Passed: ${summary.passed} | Failed: ${summary.failed}`);
if (summary.failed > 0) {
  console.log('RESULT: FAIL');
  process.exitCode = 1;
} else {
  console.log('RESULT: PASS');
}
