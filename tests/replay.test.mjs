import test from 'node:test';
import assert from 'node:assert/strict';

import { makeInput, down, up, backspace, submit, confirmLayout, hex } from './helpers.mjs';

/**
 * Replay an event script against a fresh component and return both the
 * per-event results and every verification call.
 */
function replay(script, options) {
  const harness = makeInput(options);
  const results = script.events.map((event) => harness.input.dispatch(event));
  return { ...harness, results, script };
}

function repeats(key, count, release = true) {
  const events = [];
  for (let i = 0; i < count; i += 1) events.push(down(key));
  if (release) events.push(up(key));
  return events;
}

test('replay: sustained auto-repeat of a held key produces one unit', () => {
  const { calls } = replay({
    events: [...repeats('key-a', 6), down('key-s'), ...repeats('key-s', 4), submit()],
  });

  assert.equal(calls.length, 1);
  assert.deepEqual(calls[0].bytes, Buffer.from('as', 'utf8'));
  assert.equal(hex(calls[0].bytes), '6173');
});

test('replay: hold, release, hold again produces one unit per hold', () => {
  const { calls } = replay({
    events: [
      ...repeats('key-a', 3),
      ...repeats('key-a', 2),
      submit(),
    ],
  });

  assert.deepEqual(calls[0].bytes, Buffer.from('aa', 'utf8'));
});

test('replay: combination failure is observable and only the fallback is submitted', () => {
  const { calls, results } = replay({
    events: [
      down('dead-circumflex'),
      up('dead-circumflex'),
      down('key-s'), // no declared circumflex+s combination
      up('key-s'),
      down('key-a'),
      up('key-a'),
      submit(),
    ],
  });

  const composition = results.find((result) => result.action === 'unitAdded');
  assert.equal(composition.deadFallback, true);
  assert.deepEqual(calls[0].bytes, Buffer.from('sa', 'utf8'));
});

test('replay: a failed composition followed by a fresh retry composes correctly', () => {
  const { calls } = replay({
    events: [
      down('dead-circumflex'),
      up('dead-circumflex'),
      down('key-s'), // failure: consumes the dead key
      up('key-s'),
      backspace(),
      down('dead-circumflex'),
      up('dead-circumflex'),
      down('key-e'), // with shift? no: declared ê
      up('key-e'),
      submit(),
    ],
  });

  // After the fallback 's' is removed by backspace, the retried dead key
  // composes with 'e'.
  assert.deepEqual(calls[0].bytes, Buffer.from('ê', 'utf8'));
  assert.equal(hex(calls[0].bytes), 'c3aa');
});

test('replay: mid-way layout switch keeps the old layout for the current segment', () => {
  const { calls, results } = replay({
    events: [
      down('key-q'),
      up('key-q'),
      down('key-a'),
      up('key-a'),
      confirmLayout('azerty'),
      down('key-s'),
      up('key-s'),
      submit(), // segment 1 under us-qwerty: q, a, s
      down('key-q'), // segment 2 under azerty: a
      up('key-q'),
      submit(),
      down('key-w'), // segment 3 under azerty: z
      up('key-w'),
      submit(),
    ],
  });

  const queued = results.find((result) => result.action === 'layoutQueued');
  assert.equal(queued.accepted, true);
  assert.deepEqual(
    calls.map((call) => call.bytes.toString('utf8')),
    ['qas', 'a', 'z'],
  );
});

test('replay: a switch confirmed during a dead-key composition applies after submit', () => {
  const { calls, input } = replay({
    events: [
      down('dead-acute'),
      up('dead-acute'),
      confirmLayout('azerty'),
      down('key-e'),
      up('key-e'),
      submit(),
      down('key-q'),
      up('key-q'),
      submit(),
    ],
  });

  assert.deepEqual(calls[0].bytes, Buffer.from('é', 'utf8'));
  assert.deepEqual(calls[1].bytes, Buffer.from('a', 'utf8'));
  assert.equal(input.status().activeLayoutId, 'azerty');
});

test('replay: repeated confirmation of the same queued layout is idempotent', () => {
  const { calls } = replay({
    events: [
      down('key-a'),
      up('key-a'),
      confirmLayout('azerty'),
      confirmLayout('azerty'),
      submit(),
      down('key-q'),
      up('key-q'),
      submit(),
    ],
  });

  assert.deepEqual(calls[0].bytes, Buffer.from('a', 'utf8'));
  assert.deepEqual(calls[1].bytes, Buffer.from('a', 'utf8'));
});

test('replay is deterministic: identical scripts produce identical bytes and audit shape', () => {
  const script = [
    down('dead-acute'), up('dead-acute'),
    down('key-e'), up('key-e'),
    backspace(),
    down('key-a'), up('key-a'),
    down('shift-l'), down('key-s'), up('key-s'), up('shift-l'),
    confirmLayout('azerty'),
    submit(),
    down('key-m'), up('key-m'),
    submit(),
  ];

  const first = replay({ events: script });
  const second = replay({ events: script });

  assert.deepEqual(
    first.calls.map((call) => hex(call.bytes)),
    second.calls.map((call) => hex(call.bytes)),
  );
  assert.deepEqual(first.input.getAuditLog(), second.input.getAuditLog());
});

test('replay: every submitted byte sequence matches an independently computed expectation', () => {
  // Expected strings derived from the layout tables by hand, not from the
  // component's own intermediate state.
  const { calls } = replay({
    events: [
      down('shift-l'), down('key-a'), up('key-a'), up('shift-l'), // A
      down('altgr-l'), down('key-q'), up('key-q'), up('altgr-l'), // @
      down('dead-acute'), up('dead-acute'),
      down('key-a'), up('key-a'), // á
      backspace(), // removes á
      down('key-s'), up('key-s'), // s
      submit(),
    ],
  });

  assert.deepEqual(calls[0].bytes, Buffer.from('A@s', 'utf8'));
  assert.equal(hex(calls[0].bytes), '414073');
});

test('replay: backspace walks the produced units backwards one at a time', () => {
  const { calls, input } = replay({
    events: [
      down('key-a'), up('key-a'),
      down('dead-acute'), up('dead-acute'),
      down('key-e'), up('key-e'), // é
      down('key-s'), up('key-s'),
      backspace(), backspace(), backspace(), // removes s, é, a
      submit(),
    ],
  });

  assert.deepEqual(calls[0].bytes, Buffer.from('', 'utf8'));
  // Edits are not auth outcomes, so the audit contains only the submit.
  assert.deepEqual(input.getAuditLog(), [{ layoutId: 'us-qwerty', outcome: 'completed' }]);
});
