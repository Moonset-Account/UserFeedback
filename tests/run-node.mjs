import { runAll, getPerformanceReport } from './suite.mjs';

let total = 0;
let failed = 0;

runAll((results) => {
  for (const r of results) {
    total++;
    if (r.failures.length === 0) {
      console.log(`ok   - ${r.name} (${r.passes} checks)`);
    } else {
      failed++;
      console.log(`FAIL - ${r.name}`);
      for (const f of r.failures) console.log('       ' + String(f).split('\n').join('\n       '));
    }
  }
});

const perf = getPerformanceReport();
if (perf) {
  console.log('');
  console.log('performance:',
    `${(perf.bytes / 1048576).toFixed(2)} MiB,`,
    `${perf.steps} deliveries,`,
    `${perf.elapsedMs.toFixed(1)} ms,`,
    `${perf.mbPerSec.toFixed(2)} MiB/s,`,
    `pending peak = ${perf.peak} B`);
}

console.log('');
console.log(`${total - failed}/${total} test groups passed`);
process.exit(failed ? 1 : 0);
