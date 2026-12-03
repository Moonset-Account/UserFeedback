import { test } from 'node:test';
import assert from 'node:assert/strict';
import { parsePath, encodePath, analyzeMask, canonicalKey } from '../src/path.js';
import { PatchError, ERROR_CODES as C } from '../src/errors.js';

const segN = (n) => ({ t: 'n', n });
const segX = (n) => ({ t: 'x', n });

test('parsePath reads plain identifier segments', () => {
  assert.deepEqual(parsePath('eventId'), [segN('eventId')]);
  assert.deepEqual(parsePath('customer.address.city'), [
    segN('customer'),
    segN('address'),
    segN('city'),
  ]);
  assert.deepEqual(parsePath('payload.text.content'), [
    segN('payload'),
    segN('text'),
    segN('content'),
  ]);
});

test('parsePath reads numbered extension segments', () => {
  assert.deepEqual(parsePath('#101'), [segX(101)]);
  assert.deepEqual(parsePath('customer.#201'), [segN('customer'), segX(201)]);
});

test('parsePath decodes escaped dots into map keys containing dots', () => {
  const path = String.raw`labels.a\.b`; // labels.a\.b
  assert.deepEqual(parsePath(path), [segN('labels'), segN('a.b')]);
});

test('parsePath decodes escaped backslashes', () => {
  // Source literal 'labels.back\\slash' is the encoded form for key back\slash
  // where the backslash itself is escaped as \\.
  const encoded = 'labels.back\\\\slash'; // actual text: labels.back\\slash
  const parsed = parsePath(encoded);
  assert.deepEqual(parsed, [segN('labels'), segN('back\\slash')]);
});

test('parsePath accepts JSON-style bracket spelling', () => {
  assert.deepEqual(parsePath('labels["a.b"]'), [segN('labels'), segN('a.b')]);
  assert.deepEqual(parsePath('items["weird.key"].qty'), [
    segN('items'),
    segN('weird.key'),
    segN('qty'),
  ]);
  assert.deepEqual(parsePath('a["quo\\"te"]'), [segN('a'), segN('quo"te')]);
});

test('bracket and escaped spellings share canonical identity', () => {
  const a = parsePath('labels["a.b"]');
  const b = parsePath(String.raw`labels.a\.b`);
  assert.equal(canonicalKey(a), canonicalKey(b));
  assert.equal(encodePath(a), String.raw`labels.a\.b`);
});

test('encodePath/parsePath round-trip arbitrary string keys', () => {
  const keys = ['a.b', 'a\\b', 'dot.and\\slash', 'a[b]c]', '#101', '#101x', 'with space', ''];
  for (const key of keys) {
    const segs = [segN('map'), segN(key), segN('leaf')];
    const encoded = encodePath(segs);
    const reparsed = parsePath(encoded);
    assert.deepEqual(reparsed, segs, `round-trip failed for key ${JSON.stringify(key)} encoded as ${JSON.stringify(encoded)}`);
  }
});

test('escaped "#123" stays a name segment, bare #123 is an extension', () => {
  assert.deepEqual(parsePath(String.raw`m.\#101`), [segN('m'), segN('#101')]);
  assert.deepEqual(parsePath('m.#101'), [segN('m'), segX(101)]);
});

test('parsePath rejects malformed paths', () => {
  // Source literals below use JS escaping: 'a\\' is the two-character text a\
  // (a trailing dangling backslash).
  const bad = ['', 'a..b', 'a.', '.a', 'a\\', 'a["bad', 'a[1]', 'a["x"]y'];
  for (const path of bad) {
    assert.throws(() => parsePath(path), (e) => e instanceof PatchError, `expected throw for ${JSON.stringify(path)}`);
  }
  // Generic backslash escape of a normal char is allowed and unescapes it.
  assert.deepEqual(parsePath('a\\q'), [segN('aq')]);
  assert.throws(() => parsePath('a\\'), { code: C.PATH_SYNTAX });
  assert.throws(() => parsePath(42), { code: C.PATH_SYNTAX });
});

test('analyzeMask accepts a conflict-free mask', () => {
  const { parsed } = analyzeMask(['a.b', String.raw`m.k\.x`, '#7', 'm["y"]']);
  assert.equal(parsed.length, 4);
});

test('analyzeMask rejects exact duplicate paths', () => {
  assert.throws(() => analyzeMask(['a.b', 'a.b']), { code: C.PATH_DUPLICATE });
});

test('analyzeMask rejects escaping collision (bracket vs escaped dot)', () => {
  assert.throws(
    () => analyzeMask(['labels["a.b"]', String.raw`labels.a\.b`]),
    (e) => e.code === C.KEY_COLLISION && /same key after escaping/.test(e.message),
  );
  // Reverse order also detected.
  assert.throws(
    () => analyzeMask([String.raw`labels.a\.b`, 'labels["a.b"]']),
    { code: C.KEY_COLLISION },
  );
});

test('analyzeMask rejects parent/child pairs in either order', () => {
  assert.throws(() => analyzeMask(['customer', 'customer.name']), { code: C.PARENT_CHILD });
  assert.throws(() => analyzeMask(['customer.name', 'customer']), { code: C.PARENT_CHILD });
  assert.throws(() => analyzeMask(['payload', 'payload.text.content']), { code: C.PARENT_CHILD });
  assert.throws(() => analyzeMask(['m', 'm.k']), { code: C.PARENT_CHILD });
});

test('analyzeMask reports non-string entries and non-array mask', () => {
  assert.throws(() => analyzeMask(null), { code: C.MASK_NOT_ARRAY });
  assert.throws(() => analyzeMask(['ok', 42]), { code: C.MASK_PATH_NOT_STRING });
});

test('distinct escaped keys do not collide', () => {
  // Keys "a.b" and "a\\b" (a, backslash, b) are different addresses.
  const paths = [
    encodePath([segN('m'), segN('a.b')]),
    encodePath([segN('m'), segN('a\\b')]),
  ];
  assert.notEqual(canonicalKey(parsePath(paths[0])), canonicalKey(parsePath(paths[1])));
  assert.doesNotThrow(() => analyzeMask(paths));
});
