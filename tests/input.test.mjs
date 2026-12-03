import test from 'node:test';
import assert from 'node:assert/strict';

import { InputError, createCredentialInput } from '../src/index.mjs';
import {
  makeInput,
  typeKeys,
  down,
  up,
  backspace,
  submit,
  confirmLayout,
  untrustedLayout,
} from './helpers.mjs';
function expectInputError(code) {
  return (error) => error instanceof InputError && error.code === code;
}

test('createCredentialInput validates options', () => {
  assert.throws(() => createCredentialInput(null), expectInputError('INVALID_OPTIONS'));
  assert.throws(() => createCredentialInput({}), expectInputError('INVALID_OPTIONS'));
  assert.throws(
    () => createCredentialInput({ registry: {}, initialLayoutId: 'x', verify() {} }),
    expectInputError('INVALID_OPTIONS'),
  );
  assert.throws(
    () => createCredentialInput({
      registry: makeInput().registry,
      initialLayoutId: 'not-registered',
      verify() {},
    }),
    expectInputError('UNKNOWN_LAYOUT'),
  );
  assert.throws(
    () => createCredentialInput({
      registry: makeInput().registry,
      initialLayoutId: 'us-qwerty',
      verify: 'nope',
    }),
    expectInputError('INVALID_OPTIONS'),
  );
});

test('a simple credential is submitted as normalised UTF-8 bytes', () => {
  const { input, calls } = makeInput();

  for (const event of typeKeys('key-a', 'key-s', 'key-e')) input.dispatch(event);
  input.dispatch(submit());

  assert.equal(calls.length, 1);
  assert.equal(calls[0].argCount, 1);
  assert.equal(calls[0].isBuffer, true);
  assert.deepEqual(calls[0].bytes, Buffer.from('ase', 'utf8'));
});

test('verification receives exactly one Buffer argument and nothing else', () => {
  const seen = [];
  const { input } = makeInput({
    verify(...args) {
      seen.push(args);
      return true;
    },
  });

  for (const event of [...typeKeys('key-a'), submit()]) input.dispatch(event);

  assert.equal(seen.length, 1);
  assert.equal(seen[0].length, 1);
  assert.ok(Buffer.isBuffer(seen[0][0]));
});

test('first down of a repeat is one unit; continuous hold does not add more units', () => {
  const { input, calls } = makeInput();

  // A held key emits repeated down events without intervening up events.
  input.dispatch(down('key-a'));
  input.dispatch(down('key-a'));
  input.dispatch(down('key-a'));
  input.dispatch(up('key-a'));

  input.dispatch(submit());

  assert.equal(calls.length, 1);
  assert.deepEqual(calls[0].bytes, Buffer.from('a', 'utf8'));
});

test('repeat and interleaved key sequences produce one unit per physical press', () => {
  const { input, calls } = makeInput();

  input.dispatch(down('key-a'));
  input.dispatch(up('key-a'));
  input.dispatch(down('key-s'));
  input.dispatch(down('key-a')); // interleaved before s is released
  input.dispatch(up('key-s'));
  input.dispatch(up('key-a'));
  input.dispatch(submit());

  assert.deepEqual(calls[0].bytes, Buffer.from('asa', 'utf8'));
});

test('modifier combinations resolve to declared outputs', () => {
  const { input, calls } = makeInput();

  input.dispatch(down('shift-l'));
  input.dispatch(down('key-a'));
  input.dispatch(up('key-a'));
  input.dispatch(down('key-s'));
  input.dispatch(up('key-s'));
  input.dispatch(up('shift-l'));
  input.dispatch(submit());

  assert.deepEqual(calls[0].bytes, Buffer.from('AS', 'utf8'));
});

test('modifier state changes only on down/up and affects the next keys', () => {
  const { input, calls } = makeInput();

  input.dispatch(down('key-a'));
  input.dispatch(up('key-a'));
  input.dispatch(down('shift-l'));
  input.dispatch(down('key-s'));
  input.dispatch(up('key-s'));
  input.dispatch(up('shift-l'));
  input.dispatch(submit());

  assert.deepEqual(calls[0].bytes, Buffer.from('aS', 'utf8'));
});

test('held modifiers apply as altgr combinations', () => {
  const { input, calls } = makeInput();

  input.dispatch(down('altgr-l'));
  input.dispatch(down('key-q'));
  input.dispatch(up('key-q'));
  input.dispatch(up('altgr-l'));
  input.dispatch(submit());

  assert.deepEqual(calls[0].bytes, Buffer.from('@', 'utf8'));
});

test('a dead key composes exactly once with the next output key', () => {
  const { input, calls } = makeInput();

  input.dispatch(down('dead-acute'));
  input.dispatch(down('key-e'));
  input.dispatch(submit());

  assert.deepEqual(calls[0].bytes, Buffer.from('é', 'utf8'));
});

test('failed dead-key composition falls back and consumes the dead key', () => {
  const { input, calls } = makeInput();

  // No declared combination for circumflex + s: the base output is used and
  // the dead key is consumed, so a following e is plain.
  input.dispatch(down('dead-circumflex'));
  input.dispatch(down('key-s'));
  input.dispatch(down('key-e'));
  input.dispatch(submit());

  assert.deepEqual(calls[0].bytes, Buffer.from('se', 'utf8'));
});

test('nested or repeated dead presses replace the pending dead key', () => {
  const { input, calls } = makeInput();

  input.dispatch(down('dead-acute'));
  input.dispatch(down('dead-circumflex'));
  input.dispatch(down('key-e'));
  input.dispatch(submit());

  assert.deepEqual(calls[0].bytes, Buffer.from('ê', 'utf8'));
});

test('modifiers held during a dead key combine with the composed key', () => {
  const { input, calls } = makeInput();

  input.dispatch(down('shift-l'));
  input.dispatch(down('key-a'));
  input.dispatch(submit());

  assert.deepEqual(calls[0].bytes, Buffer.from('A', 'utf8'));
});

test('unknown physical keys are ignored without disturbing state', () => {
  const { input, calls } = makeInput();

  input.dispatch(down('dead-acute'));
  input.dispatch(down('key-unknown'));
  input.dispatch(up('key-unknown'));
  input.dispatch(down('key-e'));
  input.dispatch(submit());

  assert.deepEqual(calls[0].bytes, Buffer.from('é', 'utf8'));
});

test('backspace removes one produced combination unit', () => {
  const { input, calls } = makeInput();

  for (const event of typeKeys('key-a', 'key-s', 'key-q')) input.dispatch(event);
  input.dispatch(backspace());
  input.dispatch(submit());

  // Backspace removed exactly the 'q' unit; modifiers produce no units.
  assert.deepEqual(calls[0].bytes, Buffer.from('as', 'utf8'));
});

test('a composed dead-key unit is removed by a single backspace', () => {
  const { input, calls } = makeInput();

  input.dispatch(down('dead-acute'));
  input.dispatch(down('key-e'));
  input.dispatch(backspace());
  input.dispatch(submit());

  assert.deepEqual(calls[0].bytes, Buffer.from('', 'utf8'));
});

test('backspace on empty input submits empty bytes', () => {
  const { input, calls } = makeInput();

  input.dispatch(backspace());
  input.dispatch(submit());

  assert.deepEqual(calls[0].bytes, Buffer.from('', 'utf8'));
});

test('backspace only affects the current segment, not submitted-and-cleared text', () => {
  const { input, calls } = makeInput();

  input.dispatch(down('key-a'));
  input.dispatch(submit());
  input.dispatch(backspace());
  input.dispatch(down('key-s'));
  input.dispatch(submit());

  assert.deepEqual(calls[0].bytes, Buffer.from('a', 'utf8'));
  assert.deepEqual(calls[1].bytes, Buffer.from('s', 'utf8'));
});

test('submit with a pending dead key is refused and logs only layout and outcome', () => {
  const { input, calls } = makeInput();

  input.dispatch(down('dead-acute'));
  const result = input.dispatch(submit());

  assert.equal(result.accepted, false);
  assert.equal(result.action, 'deadKeyPending');
  assert.equal(calls.length, 0);

  // The pending dead key survives, so a later composition still works.
  input.dispatch(down('key-e'));
  input.dispatch(submit());
  assert.deepEqual(calls[0].bytes, Buffer.from('é', 'utf8'));
});

test('backspace cancels an uncomposed dead key without creating or removing text', () => {
  const { input, calls } = makeInput();

  input.dispatch(down('key-a'));
  input.dispatch(down('dead-acute'));
  input.dispatch(backspace()); // cancels the dead key only
  input.dispatch(submit());

  assert.deepEqual(calls[0].bytes, Buffer.from('a', 'utf8'));
});

test('dead key composed with a modifier selects the modifier-specific result', () => {
  const { input, calls } = makeInput();

  input.dispatch(down('dead-acute'));
  input.dispatch(down('key-a'));
  input.dispatch(submit());
  assert.deepEqual(calls[0].bytes, Buffer.from('á', 'utf8'));

  input.dispatch(down('key-e'));
  input.dispatch(submit());
  assert.deepEqual(calls[1].bytes, Buffer.from('e', 'utf8'), 'dead key was consumed');
});

test('submit clears credential units; verifier result is reported but not exposed', () => {
  const { input, calls } = makeInput({ verify: () => false });

  input.dispatch(down('key-a'));
  input.dispatch(up('key-a'));
  const result = input.dispatch(submit());
  assert.equal(result.verified, false);
  assert.equal(result.action, 'submitted');

  input.dispatch(down('key-a'));
  input.dispatch(up('key-a'));
  input.dispatch(submit());
  assert.deepEqual(calls[1].bytes, Buffer.from('a', 'utf8'));
});

test('a throwing verifier clears state and does not leak characters in the error path', () => {
  const seen = [];
  const { input } = makeInput({
    verify(bytes) {
      seen.push(Buffer.from(bytes));
      throw new Error('verification exploded');
    },
  });

  input.dispatch(down('key-a'));
  input.dispatch(up('key-a'));
  assert.throws(
    () => input.dispatch(submit()),
    /verification exploded/,
  );
  assert.equal(seen.length, 1);

  // The unit was cleared before the throw propagated: the next segment starts
  // from an empty credential.
  input.dispatch(down('key-s'));
  input.dispatch(up('key-s'));
  assert.throws(() => input.dispatch(submit()));
  assert.deepEqual(seen[1], Buffer.from('s', 'utf8'));
});

test('invalid events are rejected before touching state', () => {
  const { input, calls } = makeInput();

  assert.throws(() => input.dispatch(null), expectInputError('INVALID_EVENT'));
  assert.throws(() => input.dispatch({ type: 'nope' }), expectInputError('INVALID_EVENT'));
  assert.throws(() => input.dispatch({ type: 'down' }), expectInputError('INVALID_EVENT'));
  assert.throws(() => input.dispatch({ type: 'down', key: 'key a' }), expectInputError('INVALID_EVENT'));
  assert.throws(
    () => input.dispatch({ type: 'layoutConfirmation' }),
    expectInputError('INVALID_EVENT'),
  );
  assert.throws(
    () => input.dispatch({ type: 'layoutConfirmation', layoutId: 'unknown' }),
    expectInputError('UNKNOWN_LAYOUT'),
  );

  input.dispatch(down('key-a'));
  input.dispatch(up('key-a'));
  input.dispatch(submit());
  assert.deepEqual(calls[0].bytes, Buffer.from('a', 'utf8'));
});

test('dispatch return values are frozen and carry status words, never text', () => {
  const { input } = makeInput();
  const results = [
    input.dispatch(down('key-a')),
    input.dispatch(down('dead-acute')),
    input.dispatch(down('key-e')),
    input.dispatch(backspace()),
  ];

  for (const result of results) {
    assert.ok(Object.isFrozen(result), 'results are frozen');
    assert.equal(typeof result.accepted, 'boolean');
    assert.equal(typeof result.action, 'string');
    // Actions are fixed identifiers, not user data.
    assert.match(result.action, /^[a-zA-Z]+$/);
  }

  assert.equal(results[0].action, 'unitAdded');
  assert.equal(results[1].action, 'deadKeySet');
  assert.equal(results[2].action, 'unitAdded');
  assert.equal(results[3].action, 'unitRemoved');
  assert.deepEqual(Object.keys(results[2]).sort(), ['accepted', 'action', 'deadFallback']);
});

test('status exposes layout metadata only, never credential content', () => {
  const { input } = makeInput();

  input.dispatch(down('key-a'));
  input.dispatch(down('dead-acute'));

  const status = input.status();
  assert.deepEqual(status, {
    activeLayoutId: 'us-qwerty',
    pendingLayoutId: null,
    pendingDeadKey: true,
  });
  assert.ok(Object.isFrozen(status));
});

test('untrusted layout confirmations are ignored', () => {
  const { input, calls } = makeInput();

  input.dispatch(down('key-a'));
  input.dispatch(untrustedLayout('azerty'));
  assert.equal(input.status().pendingLayoutId, null);

  input.dispatch(down('key-s'));
  input.dispatch(submit());

  // Subsequent input still uses the original layout.
  input.dispatch(down('key-q'));
  input.dispatch(submit());

  assert.deepEqual(calls[0].bytes, Buffer.from('as', 'utf8'));
  assert.deepEqual(calls[1].bytes, Buffer.from('q', 'utf8'));
});

test('a custom trust gate decides which confirmations count', () => {
  const gate = (event, seen) => (seen.push(event.trusted), event.trusted === true);

  const { input, calls } = makeInput({
    trustedConfirmation: (event) => gate(event, []),
  });

  input.dispatch(down('key-a'));
  input.dispatch(confirmLayout('azerty', { trusted: true }));
  input.dispatch(submit());

  input.dispatch(down('key-q'));
  input.dispatch(submit());

  assert.deepEqual(calls[1].bytes, Buffer.from('a', 'utf8'), 'azerty maps key-q to a');
});
