import test from 'node:test';
import assert from 'node:assert/strict';

import {
  defineLayout,
  createLayoutRegistry,
  LayoutError,
  InputError,
} from '../src/index.mjs';
import { US_LAYOUT, AZ_LAYOUT } from './helpers.mjs';

function expectLayoutError(code) {
  return (error) => error instanceof LayoutError && error.code === code;
}

test('defineLayout accepts a valid specification and freezes it deeply', () => {
  const layout = defineLayout(US_LAYOUT);

  assert.equal(layout.id, 'us-qwerty');
  assert.deepEqual(layout.modifiers, ['shift', 'altgr']);
  assert.deepEqual(layout.combinations, US_LAYOUT.combinations);
  assert.ok(Object.isFrozen(layout));
  assert.ok(Object.isFrozen(layout.keys));
  assert.ok(Object.isFrozen(layout.keys['key-a']));
  assert.ok(Object.isFrozen(layout.combinations[0]));

  const again = defineLayout(layout);
  assert.equal(again, layout);
});

test('defineLayout rejects malformed top-level fields', () => {
  assert.throws(() => defineLayout(null), expectLayoutError('INVALID_LAYOUT'));
  assert.throws(() => defineLayout([]), expectLayoutError('INVALID_LAYOUT'));
  assert.throws(
    () => defineLayout({ ...US_LAYOUT, unknown: true }),
    expectLayoutError('UNKNOWN_FIELD'),
  );
  assert.throws(
    () => defineLayout({ ...US_LAYOUT, id: 'bad id with spaces' }),
    expectLayoutError('INVALID_LAYOUT_ID'),
  );
  assert.throws(
    () => defineLayout({ ...US_LAYOUT, modifiers: 'shift' }),
    expectLayoutError('INVALID_LAYOUT'),
  );
  assert.throws(
    () => defineLayout({ ...US_LAYOUT, modifiers: ['shift', 'shift'] }),
    expectLayoutError('DUPLICATE_MODIFIER'),
  );
  assert.throws(
    () => defineLayout({
      id: 'empty',
      modifiers: [],
      keys: {},
    }),
    expectLayoutError('INVALID_LAYOUT'),
  );
});

test('defineLayout validates physical key definitions', () => {
  const base = { id: 'x', modifiers: ['shift'], keys: {}, combinations: [] };
  const withKeys = (keys) => ({ ...base, keys });

  assert.throws(
    () => defineLayout(withKeys({ 'k1': { output: 'a', dead: 'acute' } })),
    expectLayoutError('INVALID_KEY_DEFINITION'),
  );
  assert.throws(
    () => defineLayout(withKeys({ 'k1': {} })),
    expectLayoutError('INVALID_KEY_DEFINITION'),
  );
  assert.throws(
    () => defineLayout(withKeys({ 'k1': { modifier: 'ctrl' } })),
    expectLayoutError('UNDECLARED_MODIFIER'),
  );
  assert.throws(
    () => defineLayout(withKeys({ 'k1': { output: 'a', extra: 1 } })),
    expectLayoutError('UNKNOWN_FIELD'),
  );
  assert.throws(
    () => defineLayout(withKeys({ 'k1': { output: '' } })),
    expectLayoutError('INVALID_OUTPUT'),
  );
  assert.throws(
    () => defineLayout(withKeys({ 'k1': { output: 'a\u0000' } })),
    expectLayoutError('INVALID_OUTPUT'),
  );
  assert.throws(
    () => defineLayout(withKeys({ 'k1': { output: '\ud800' } })),
    expectLayoutError('INVALID_OUTPUT'),
  );
  assert.throws(
    () => defineLayout(withKeys({ 'k1': { output: 'x'.repeat(17) } })),
    expectLayoutError('OUTPUT_TOO_LONG'),
  );
});

test('defineLayout validates combination entries', () => {
  const layout = (combinations) =>
    defineLayout({ id: 'c', modifiers: ['shift'], keys: { k1: { output: 'a' } }, combinations });

  assert.throws(
    () => layout([{ key: 'key-missing', output: 'b' }]),
    expectLayoutError('UNKNOWN_COMBINATION_KEY'),
  );
  assert.throws(
    () => layout([{ key: 'k1', modifiers: ['alt'], output: 'b' }]),
    expectLayoutError('UNDECLARED_MODIFIER'),
  );
  assert.throws(
    () => layout([{ key: 'k1', dead: 'acute', output: 'b' }]),
    expectLayoutError('UNKNOWN_DEAD_MARK'),
  );
  assert.throws(
    () => layout([{ key: 'k1', output: 'b' }]),
    expectLayoutError('REDUNDANT_COMBINATION'),
  );
  assert.throws(
    () => layout([
      { key: 'k1', modifiers: ['shift'], output: 'b' },
      { key: 'k1', modifiers: ['shift'], output: 'c' },
    ]),
    expectLayoutError('DUPLICATE_COMBINATION'),
  );
  assert.throws(
    () => layout([{ key: 'k1', modifiers: ['shift'], output: '\u0007' }]),
    expectLayoutError('INVALID_OUTPUT'),
  );
});

test('combination keys must be output keys, not modifiers or dead keys', () => {
  assert.throws(
    () => defineLayout({
      id: 'd',
      modifiers: ['shift'],
      keys: { m: { modifier: 'shift' } },
      combinations: [{ key: 'm', modifiers: ['shift'], output: 'x' }],
    }),
    expectLayoutError('INVALID_COMBINATION_KEY'),
  );
});

test('createLayoutRegistry registers unique layouts by id', () => {
  const registry = createLayoutRegistry([US_LAYOUT, AZ_LAYOUT]);

  assert.deepEqual(registry.ids(), ['us-qwerty', 'azerty']);
  assert.equal(registry.get('azerty').id, 'azerty');
  assert.ok(registry.has('us-qwerty'));

  const added = registry.register({
    id: 'third',
    modifiers: [],
    keys: { k: { output: 'z' } },
  });
  assert.equal(added.id, 'third');
  assert.ok(registry.has('third'));

  assert.throws(
    () => registry.register({ id: 'azerty', modifiers: [], keys: { k: { output: 'y' } } }),
    expectLayoutError('DUPLICATE_LAYOUT'),
  );

  assert.throws(() => createLayoutRegistry('nope'), (error) =>
    error instanceof InputError && error.code === 'INVALID_OPTIONS');
});

test('the returned layout definition does not expose internal tables', () => {
  const layout = defineLayout(US_LAYOUT);
  const keys = Object.keys(layout);
  assert.deepEqual(keys.sort(), ['combinations', 'id', 'keys', 'modifiers']);
  // Plain data only: no lookup maps or functions leak out.
  const json = JSON.stringify(layout);
  assert.ok(json.includes('"key-a"'));
  assert.equal(typeof layout.keys, 'object');
});
