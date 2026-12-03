import test from 'node:test';
import assert from 'node:assert/strict';

import { makeInput, down, up, backspace, submit, confirmLayout, untrustedLayout, hex, LEAK_LAYOUT } from './helpers.mjs';

test('audit entries contain only the layout code and completed/cancelled', () => {
  const { input } = makeInput();

  input.dispatch(down('key-a'));
  input.dispatch(up('key-a'));
  input.dispatch(backspace());
  input.dispatch(down('dead-acute'));
  input.dispatch(up('dead-acute'));
  input.dispatch(backspace());
  input.dispatch(confirmLayout('azerty'));
  input.dispatch(untrustedLayout('azerty'));
  input.dispatch(submit());

  const log = input.getAuditLog();
  // Trusted confirmation, rejected confirmation and one submit: three auth
  // outcomes. Backspaces and key taps produce no entries.
  assert.equal(log.length, 3, 'only auth outcomes are audited');
  for (const entry of log) {
    assert.deepEqual(Object.keys(entry).sort(), ['layoutId', 'outcome']);
    assert.equal(typeof entry.layoutId, 'string');
    assert.match(entry.layoutId, /^[A-Za-z0-9._-]{1,64}$/);
    assert.ok(['completed', 'cancelled'].includes(entry.outcome));
  }
});

test('audit log never contains credential characters or lengths', () => {
  // A dedicated layout whose id, keys and characters cannot appear in the
  // structural field names of the audit entries, so any hit is a real leak.
  const { input, calls } = makeInput({
    layouts: [LEAK_LAYOUT],
    initialLayoutId: 'lxq',
  });

  input.dispatch(down('kz')); // 'W'
  input.dispatch(up('kz'));
  input.dispatch(down('kd')); // dead mark 'qm'
  input.dispatch(up('kd'));
  input.dispatch(down('kf')); // composes to 'é'
  input.dispatch(up('kf'));
  input.dispatch(backspace()); // removes the composed unit
  input.dispatch(down('kf'));
  input.dispatch(up('kf'));
  input.dispatch(submit());

  assert.equal(calls[0].bytes.toString('utf8'), 'W$');

  const serialized = JSON.stringify(input.getAuditLog());
  for (const needle of ['W', '$', 'é', 'kz', 'kf', 'kd', 'qm']) {
    assert.ok(!serialized.includes(needle), `audit leaked ${JSON.stringify(needle)}: ${serialized}`);
  }

  // No digits at all: no sequence numbers, counts or byte lengths leak.
  assert.ok(!/\d/.test(serialized), `audit leaked a count or length: ${serialized}`);
  assert.equal(input.getAuditLog().length, 1);
});

test('audit records the layout in force for each auth outcome', () => {
  const { input } = makeInput();

  input.dispatch(confirmLayout('azerty'));
  input.dispatch(down('key-a'));
  input.dispatch(submit()); // still us-qwerty
  input.dispatch(down('key-q'));
  input.dispatch(submit()); // azerty

  // One confirmation plus two submissions: each is an auth outcome.
  const log = input.getAuditLog();
  assert.deepEqual(log, [
    { layoutId: 'azerty', outcome: 'completed' }, // confirmation queued
    { layoutId: 'us-qwerty', outcome: 'completed' }, // submit 1
    { layoutId: 'azerty', outcome: 'completed' }, // submit 2
  ]);
});

test('audit outcomes reflect verification result and refused submit', () => {
  const { input } = makeInput({ verify: () => false });

  input.dispatch(down('key-a'));
  input.dispatch(submit());
  input.dispatch(down('dead-acute'));
  input.dispatch(submit());

  const log = input.getAuditLog();
  assert.deepEqual(log, [
    { layoutId: 'us-qwerty', outcome: 'cancelled' }, // verifier said no
    { layoutId: 'us-qwerty', outcome: 'cancelled' }, // pending dead key refused
  ]);
  assert.equal(input.status().pendingDeadKey, true);
});

test('audit is append-only and detached from internal state', () => {
  const { input } = makeInput();

  input.dispatch(confirmLayout('azerty'));
  const snapshot = input.getAuditLog();
  assert.ok(Object.isFrozen(snapshot));
  assert.equal(snapshot.length, 1);

  input.dispatch(down('key-a'));
  input.dispatch(submit());

  assert.equal(snapshot.length, 1, 'earlier snapshot is not mutated');
  assert.equal(input.getAuditLog().length, 2);
  assert.ok(Object.isFrozen(input.getAuditLog()[1]));
});

test('submitted bytes are the canonical normalised form (NFC)', () => {
  const { input, calls } = makeInput();

  // The base 'e' is followed by a combining acute mark; submission must
  // hand over the NFC-composed form.
  input.dispatch(down('key-e'));
  input.dispatch(up('key-e'));
  input.dispatch(down('key-accent'));
  input.dispatch(up('key-accent'));
  input.dispatch(submit());

  const expected = Buffer.from('e\u0301'.normalize('NFC'), 'utf8');
  assert.deepEqual(calls[0].bytes, expected);
  assert.equal(hex(calls[0].bytes), 'c3a9');
  // The un-normalised byte sequence would have been 65cc81.
  assert.notEqual(hex(calls[0].bytes), '65cc81');
});

test('a composed unit is one unit even when the output has combining marks', () => {
  const { input, calls } = makeInput();

  input.dispatch(down('key-accent')); // one unit, combining mark only
  input.dispatch(up('key-accent'));
  input.dispatch(backspace());
  input.dispatch(down('key-a'));
  input.dispatch(up('key-a'));
  input.dispatch(submit());

  assert.deepEqual(calls[0].bytes, Buffer.from('a', 'utf8'));
});

test('submission hands a fresh Buffer to verification, not an internal view', () => {
  const { input, calls } = makeInput();

  input.dispatch(down('key-a'));
  input.dispatch(up('key-a'));
  input.dispatch(submit());
  const first = calls[0].bytes;

  // Mutating the submitted copy must not affect later verification.
  first.fill(0x58);

  input.dispatch(down('key-a'));
  input.dispatch(up('key-a'));
  input.dispatch(submit());
  assert.equal(calls[1].bytes.toString('utf8'), 'a');

  // And the two calls received distinct buffer objects.
  assert.notEqual(calls[0].bytes, calls[1].bytes);
});
