import { test } from 'node:test';
import assert from 'node:assert/strict';
import { makeFrame, createRng } from '../src/generator.js';
import { summarizeFrame } from '../src/frames.js';
import { encodeFrame, utf8ByteLength, MAX_PACKET_BYTES } from '../src/protocol.js';

// The public sample scenario, rendered as three concrete frames:
// three frames update, each column carries an opposite-direction spike,
// and every column's final sample is back at zero.

const SEED = 1;

function buildThree() {
  const rng = createRng(SEED);
  const rows = [];
  for (let seq = 1; seq <= 3; seq += 1) {
    const frame = makeFrame({ seq, rng, spike: true });
    const summary = summarizeFrame(frame);
    const packet = encodeFrame(summary.left, summary.right);
    rows.push({ seq, summary, packet, bytes: utf8ByteLength(packet) });
  }
  return rows;
}

test('three-frame sample scenario: each column shows its own min/max/last', () => {
  const rows = buildThree();
  for (const row of rows) {
    assert.equal(row.summary.left.last, 0, `seq ${row.seq} left last settles to zero`);
    assert.equal(row.summary.right.last, 0, `seq ${row.seq} right last settles to zero`);
    assert.ok(row.summary.left.max >= 60, `seq ${row.seq} left positive spike`);
    assert.ok(row.summary.right.min <= -60, `seq ${row.seq} right negative spike`);
    assert.ok(row.summary.counts.left >= 17 && row.summary.counts.left <= 37);
    assert.ok(row.summary.counts.right >= 17 && row.summary.counts.right <= 37);
    assert.ok(row.bytes <= MAX_PACKET_BYTES, `seq ${row.seq} packet ${row.bytes} B`);
    assert.equal(row.packet, encodeFrame(row.summary.left, row.summary.right));
  }

  // Three distinct frames, three distinct summaries: no cross-frame merging.
  assert.deepEqual(rows.map((r) => r.seq), [1, 2, 3]);
  const distinct = new Set(rows.map((r) => `${r.summary.left.max}|${r.summary.right.min}`));
  assert.equal(distinct.size, 3);

  // Last values being equal (all zero) does not collapse the per-column story.
  for (const row of rows) {
    const leftLast = row.summary.left.last;
    const rightLast = row.summary.right.last;
    assert.equal(leftLast, rightLast);
    assert.notEqual(row.summary.left.max, leftLast);
    assert.notEqual(row.summary.right.min, rightLast);
  }

  // Print the concrete frames so the README evidence section can quote real
  // numbers rather than invented ones.
  for (const row of rows) {
    const { summary, packet, bytes } = row;
    console.log(
      `seq ${row.seq} | samples L=${summary.counts.left} R=${summary.counts.right} ` +
      `| L ${summary.left.min}/${summary.left.max}/${summary.left.last} ` +
      `| R ${summary.right.min}/${summary.right.max}/${summary.right.last} ` +
      `| ${bytes}B ${packet}`
    );
  }
});
