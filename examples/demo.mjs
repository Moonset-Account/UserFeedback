// Manual, step-by-step demo: prints source cumulative, downstream cumulative
// and the carried remaining fraction after every inbound message, including
// suspension, recovery, range change, reversal (old ratio) and repeated
// reversal. Run: node examples/demo.mjs
import { PulseAdapter } from '../src/adapter.mjs';

const adapter = new PulseAdapter();

const batches = [
  // channel A: ratio 2/3, carry-over + a reversal after a range change
  [{ type: 'range', channel: 'A', seq: 0, ratio: { n: 2, d: 3 } }],
  [{ type: 'pulse', channel: 'A', seq: 1, pulses: 1 }],
  [{ type: 'pulse', channel: 'A', seq: 2, pulses: 1 }],
  [{ type: 'pulse', channel: 'A', seq: 3, pulses: 1 }],
  // channel B interleaves on ratio 1/2 and hits a half on both sides
  [{ type: 'range', channel: 'B', seq: 0, ratio: { n: 1, d: 2 } }],
  [{ type: 'pulse', channel: 'B', seq: 1, pulses: 1 }], // 1/2 -> even 0
  [{ type: 'pulse', channel: 'B', seq: 2, pulses: -2 }], // -1/2 -> even 0
  // gap on A: seq5 arrives before seq4, must suspend
  [{ type: 'pulse', channel: 'A', seq: 5, pulses: 1 }],
  // reversal referencing the suspended pulse's predecessor while gap exists:
  // seq4 fills the gap and drains seq5
  [{ type: 'pulse', channel: 'A', seq: 4, pulses: -1 }],
  // range change: accumulated physical quantity stays valid
  [{ type: 'range', channel: 'A', seq: 6, ratio: { n: 1, d: 6 } }],
  [{ type: 'pulse', channel: 'A', seq: 7, pulses: 3 }],
  // reverse an old pulse: must use the 2/3 ratio stamped on it
  [{ type: 'reversal', channel: 'A', seq: 8, ref: 3 }],
  // repeat the reversal: idempotent, no rewrite
  [{ type: 'reversal', channel: 'A', seq: 9, ref: 3 }],
];

for (const batch of batches) {
  const res = adapter.receiveBatch(batch);
  const m = batch[0];
  const tag = `${m.type} ${m.channel}#${m.seq}`;
  const flags = [
    res.suspended.length ? 'SUSPENDED' : '',
    res.emitted.length ? `emit ${res.emitted.map((e) => `${e.channel} Δ${e.delta}→${e.cumulative}`).join(', ')}` : '',
    res.ignored.length ? `ignored: ${res.ignored.map((i) => i.reason).join(', ')}` : '',
  ]
    .filter(Boolean)
    .join(' | ');
  console.log(`- ${tag.padEnd(16)} ${flags}`);
}

console.log('\nper-step checkable trace (source / downstream / remainder):');
for (const line of adapter.renderTrace()) {
  console.log('  ' + line);
}

console.log('\nfinal states:');
for (const ch of ['A', 'B']) {
  const s = adapter.getState(ch);
  console.log(
    `  ${ch}: ratio=${s.ratio ? `${s.ratio.n}/${s.ratio.d}` : 'n/a'} ` +
      `source=${s.exact.n}/${s.exact.d} downstream=${s.emitted} ` +
      `remainder=${s.remainingFraction.n}/${s.remainingFraction.d}`,
  );
}

console.log('\ndownstream messages emitted (immutable, net adjustments only):');
for (const m of adapter.getEmitted()) {
  console.log(`  ${m.id} ${m.kind} ${m.channel} sourceSeq=${m.sourceSeq} delta=${m.delta} cumulative=${m.cumulative}`);
}
