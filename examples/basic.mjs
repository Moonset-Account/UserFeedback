/**
 * Demo: a three-segment telemetry rule with a trillion-step segment,
 * a forward read and an inverse source set.
 * Run: node examples/basic.mjs
 */
import { TelemetryEngine } from '../src/index.mjs';

const engine = new TelemetryEngine([
  { a: 2, b: 1, mod: 10, steps: 3 },          // warm-up segment
  { a: 3, b: 2, mod: 12, steps: 1_000_000_000_000 }, // trillion-step segment
  { a: 1, b: -1, mod: 7, steps: 5 },          // tail segment
]);

const total = engine.totalSteps();
console.log('segments:', engine.segments().length, 'total steps:', total.toString());

const start = 1n;
const reading = engine.forward(start, total);
console.log(`forward: start=${start} -> reading at T=${total}: ${reading}`);

const sources = engine.inverseToStart(total, reading);
console.log(`inverse sources for end=${reading}: ${sources.length} AP set(s)`);
for (const ap of sources) {
  console.log('  ', ap.toString(), '=> enumerated (small set):', ap.toArray(20).map(String).join(', '));
  console.log('     forward(ap.first) =', engine.forward(ap.first, total), '(must equal', reading + ')');
}

// Replace the middle segment and re-query the cross-segment interval.
engine.replaceSegment(1, { a: 0, b: 9, mod: 12, steps: 1_000_000_000_000 });
const reading2 = engine.forward(start, total);
const sources2 = engine.inverseToStart(total, reading2);
console.log('\nafter replacing middle segment with constant rule a=0,b=9,m=12:');
console.log(`forward -> ${reading2}; inverse pieces: ${sources2.length}`);
for (const ap of sources2) console.log('  ', ap.toString());
