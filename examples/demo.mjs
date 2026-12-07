// Offline synthetic demo for migration-replay. Run with: node examples/demo.mjs
// Uses only in-memory synthetic data; no network, no dependencies.

import { createMigrationReplay } from '../src/index.js';

// Key space [0, 20) split at 10: left node owns [0,10), right owns [10,20).
const session = createMigrationReplay({
  interval: { start: 0, end: 20, split: 10 },
  // Deliberately reversed arrival order (newest version delivered first).
  operations: [
    { kind: 'put', version: 10, key: 2, value: 'L-k2-v10' },
    { kind: 'put', version: 9, key: 15, value: 'R-k15-v9' },
    { kind: 'put', version: 8, key: 1, value: 'L-k1-v8-high' },
    { kind: 'put', version: 7, key: 14, value: 'R-k14-v7-rewrite' },
    { kind: 'put', version: 6, key: 5, value: 'L-k5-v6-rewrite' },
    { kind: 'deleteRange', version: 5, start: 5, end: 15 }, // crosses split 10
    { kind: 'put', version: 4, key: 14, value: 'R-k14-v4-old' },
    { kind: 'put', version: 3, key: 5, value: 'L-k5-v3-old' },
    { kind: 'put', version: 2, key: 12, value: 'R-k12-v2-old' },
    { kind: 'put', version: 1, key: 1, value: 'L-k1-v1-late-old' },
  ],
  // Left missed version 5 (the cross-boundary delete); right has the full log.
  received: {
    left: [{ from: 1, to: 4 }, { from: 6, to: 10 }],
    right: [{ from: 1, to: 10 }],
  },
});

const fmtRange = (r) => `[${r.from}, ${r.to}]`;

console.log('=== Migration replay demo (synthetic, offline) ===');
console.log('Topology:', JSON.stringify(session.topology.sides, (k, v) =>
  typeof v === 'function' ? undefined : v));

const status = session.status();
console.log('\n-- Frontier readiness --');
console.log('Highest common readable version:', status.highestCommonVersion);
console.log('Blocking intervals:', status.blockers.map((b) => `${b.side} ${fmtRange(b.range)}`).join(', ') || '(none)');
for (const side of status.sides) {
  console.log(`  ${side.side}: prefixEnd=${side.prefixEnd}, gaps=${side.gaps.map(fmtRange).join(', ') || 'none'}`);
}

for (const target of [4, 5, 10]) {
  const result = session.read(target);
  console.log(`\n-- Reader at historical version ${target} --`);
  console.log('  publishable overall view:', result.published);
  console.log('  blockers:', result.blockers.map((b) => `${b.side} ${fmtRange(b.range)}`).join(', ') || '(none)');
  console.log('  live keys:', result.view.sortedEntries().map((e) => `${e.key}=${JSON.stringify(e.value)}@v${e.version}`).join(', ') || '(empty)');
  console.log('  tombstones:', result.view.tombstones().map((t) => `key ${t.key}@v${t.version}`).join(', ') || '(none)');
}

console.log('\n-- Split delete v5 routing plan --');
for (const plan of session.plan.deletePlans) {
  console.log(`delete@${plan.version} ${JSON.stringify(plan.range)} crosses=${plan.crosses}`);
  for (const f of plan.fragments) {
    console.log(`  -> ${f.side} fragment ${JSON.stringify(f.range)} covers old points:`,
      f.covers.map((c) => `k${c.key}@v${c.version}`).join(', ') || '(none)');
  }
}
