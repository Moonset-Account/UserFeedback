import test from 'node:test';
import assert from 'node:assert/strict';

import {
  makeInput,
  down,
  up,
  submit,
  backspace,
  confirmLayout,
  US_LAYOUT,
  AZ_LAYOUT,
  THIRD_LAYOUT,
} from './helpers.mjs';

test('a confirmed layout is not applied mid-segment; it applies at the next segment', () => {
  const { input, calls } = makeInput();

  // Start typing under us-qwerty.
  input.dispatch(down('key-q'));
  input.dispatch(up('key-q'));
  assert.equal(input.status().activeLayoutId, 'us-qwerty');

  // Trusted confirmation of azerty arrives while the credential is edited.
  input.dispatch(confirmLayout('azerty'));
  assert.equal(input.status().activeLayoutId, 'us-qwerty');
  assert.equal(input.status().pendingLayoutId, 'azerty');

  // The rest of the current credential is still assembled with us-qwerty.
  input.dispatch(down('key-a'));
  input.dispatch(submit());

  assert.deepEqual(calls[0].bytes, Buffer.from('qa', 'utf8'), 'current segment kept us-qwerty');

  // Next segment starts on azerty.
  input.dispatch(down('key-q'));
  input.dispatch(submit());
  assert.deepEqual(calls[1].bytes, Buffer.from('a', 'utf8'));
  assert.equal(input.status().activeLayoutId, 'azerty');
  assert.equal(input.status().pendingLayoutId, null);
});

test('layout switch happens only at submit, not at start-of-typing or backspace', () => {
  const { input, calls } = makeInput();

  input.dispatch(confirmLayout('azerty'));
  input.dispatch(down('key-a'));
  input.dispatch(backspace());
  input.dispatch(down('key-s'));
  input.dispatch(submit());

  assert.deepEqual(calls[0].bytes, Buffer.from('s', 'utf8'), 'still us-qwerty during segment');
  assert.equal(input.status().activeLayoutId, 'azerty');

  input.dispatch(down('key-w'));
  input.dispatch(submit());
  assert.deepEqual(calls[1].bytes, Buffer.from('z', 'utf8'), 'azerty maps key-w to z');
});

test('a second confirmation before the segment ends replaces the queued layout', () => {
  const { input, calls } = makeInput({ layouts: [US_LAYOUT, AZ_LAYOUT, THIRD_LAYOUT] });

  input.dispatch(down('key-a'));
  input.dispatch(confirmLayout('azerty'));
  input.dispatch(confirmLayout('third-layout'));
  assert.equal(input.status().pendingLayoutId, 'third-layout');

  input.dispatch(up('key-a'));
  input.dispatch(submit());
  assert.deepEqual(calls[0].bytes, Buffer.from('a', 'utf8'), 'old layout produced this segment');
  assert.equal(input.status().activeLayoutId, 'third-layout');

  // third-layout maps key-a to ß, proving which queued confirmation won.
  input.dispatch(down('key-a'));
  input.dispatch(up('key-a'));
  input.dispatch(submit());
  assert.deepEqual(calls[1].bytes, Buffer.from('ß', 'utf8'));
});

test('confirming the active layout withdraws a queued switch', () => {
  const { input, calls } = makeInput();

  input.dispatch(confirmLayout('azerty'));
  input.dispatch(confirmLayout('us-qwerty'));
  assert.equal(input.status().pendingLayoutId, null);

  input.dispatch(down('key-q'));
  input.dispatch(submit());
  assert.deepEqual(calls[0].bytes, Buffer.from('q', 'utf8'));
  assert.equal(input.status().activeLayoutId, 'us-qwerty');
});

test('an untrusted confirmation never becomes the pending layout', () => {
  const { input } = makeInput();

  input.dispatch(down('key-a'));
  input.dispatch({ type: 'layoutConfirmation', layoutId: 'azerty', trusted: false });
  assert.equal(input.status().pendingLayoutId, null);
  assert.equal(input.status().activeLayoutId, 'us-qwerty');
});

test('a layout queued before any input applies to the very next segment', () => {
  const { input, calls } = makeInput();

  input.dispatch(confirmLayout('azerty'));
  input.dispatch(submit()); // empty submit still ends a segment

  input.dispatch(down('key-m'));
  input.dispatch(submit());
  assert.deepEqual(calls[1].bytes, Buffer.from(',', 'utf8'));
  assert.equal(input.status().activeLayoutId, 'azerty');
});

test('switch mid-way through a dead-key composition does not disturb the pending unit', () => {
  const { input, calls } = makeInput();

  input.dispatch(down('dead-acute'));
  input.dispatch(confirmLayout('azerty'));
  // key-e exists only in us-qwerty; still active until the segment ends.
  input.dispatch(down('key-e'));
  input.dispatch(submit());

  assert.deepEqual(calls[0].bytes, Buffer.from('é', 'utf8'));
  assert.equal(input.status().activeLayoutId, 'azerty');
});

test('a dead key pending at a refused submit keeps the current layout despite a queued switch', () => {
  const { input, calls } = makeInput();

  input.dispatch(down('dead-acute'));
  input.dispatch(confirmLayout('azerty'));
  const refused = input.dispatch(submit());

  assert.equal(refused.action, 'deadKeyPending');
  assert.equal(input.status().activeLayoutId, 'us-qwerty');
  assert.equal(input.status().pendingLayoutId, 'azerty');

  input.dispatch(down('key-e'));
  input.dispatch(submit());
  assert.deepEqual(calls[0].bytes, Buffer.from('é', 'utf8'));
});

test('interleaved held keys across a layout switch do not leak into the new segment', () => {
  const { input, calls } = makeInput();

  // Hold shift in the old layout, submit, then type in the new layout.
  input.dispatch(down('shift-l'));
  input.dispatch(down('key-a'));
  input.dispatch(confirmLayout('azerty'));
  input.dispatch(submit());

  // shift-l is still physically held; azerty also declares shift-l.
  input.dispatch(down('key-q'));
  input.dispatch(up('key-q'));
  input.dispatch(up('shift-l'));
  input.dispatch(submit());

  assert.deepEqual(calls[0].bytes, Buffer.from('A', 'utf8'));
  assert.deepEqual(calls[1].bytes, Buffer.from('A', 'utf8'), 'shift still held maps key-q to A');
});

test('the queued layout is used at the segment boundary even when verification fails', () => {
  const { input, calls } = makeInput({ verify: () => false });

  input.dispatch(down('key-a'));
  input.dispatch(confirmLayout('azerty'));
  input.dispatch(submit());

  assert.equal(calls[0].bytes.toString('utf8'), 'a');
  assert.equal(input.status().activeLayoutId, 'azerty');

  input.dispatch(down('key-s'));
  input.dispatch(submit());
  assert.deepEqual(calls[1].bytes, Buffer.from('s', 'utf8'));
});
