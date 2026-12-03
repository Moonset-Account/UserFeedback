import { test } from 'node:test';
import assert from 'node:assert/strict';
import { applyPatch, PatchError, ERROR_CODES as C } from '../src/index.js';
import { schema, baseMessage, P, makePatch, set, del } from './fixtures.js';

const apply = (base, entries) => applyPatch(base, makePatch(entries), schema);

test('scalar set returns a new message and never mutates the base', () => {
  const base = baseMessage();
  const before = structuredClone(base);
  const result = apply(base, [set(P.version, 2)]);
  assert.equal(result.version, 2);
  assert.equal(base.version, 1);
  assert.deepEqual(base, before);
  assert.notEqual(result, base);
});

test('masked path without a value means deletion', () => {
  const base = baseMessage();
  const result = apply(base, [del(P.active)]);
  assert.equal(Object.hasOwn(result, 'active'), false);
  assert.equal(Object.hasOwn(base, 'active'), true);
  // Sibling fields untouched.
  assert.equal(result.eventId, 'evt-1');
  assert.equal(result.version, 1);
});

test('explicit null is stored for a nullable field (distinct from deletion)', () => {
  const result = apply(baseMessage(), [set(P.remark, null)]);
  assert.equal(result.remark, null);
  assert.equal(Object.hasOwn(result, 'remark'), true);

  const deleted = apply(baseMessage(), [del(P.remark)]);
  assert.equal(Object.hasOwn(deleted, 'remark'), false);
});

test('explicit null on a non-nullable field rejects the whole patch', () => {
  const base = baseMessage();
  assert.throws(
    () => apply(base, [set(P.version, null)]),
    (e) => e instanceof PatchError && e.code === C.SCHEMA_VIOLATION && /not allowed by schema/.test(e.message),
  );
  // Input untouched after the failed whole-patch application.
  assert.equal(base.version, 1);
});

test('scalar type mismatches reject the patch', () => {
  assert.throws(() => apply(baseMessage(), [set(P.version, 'not-a-number')]), { code: C.SCHEMA_VIOLATION });
  assert.throws(() => apply(baseMessage(), [set(P.active, 'yes')]), { code: C.SCHEMA_VIOLATION });
  assert.throws(() => apply(baseMessage(), [set(P.eventId, 123)]), { code: C.SCHEMA_VIOLATION });
});

test('nested record deep update keeps sibling fields', () => {
  const result = apply(baseMessage(), [set(P.city, 'Beijing')]);
  assert.equal(result.customer.address.city, 'Beijing');
  assert.equal(result.customer.address.zip, '200000');
  assert.equal(result.customer.name, 'Ada');
  assert.equal(result.customer.age, 36);
});

test('whole record replacement validates and replaces', () => {
  const result = apply(baseMessage(), [
    set('customer.address', { city: 'Shenzhen', zip: '518000' }),
  ]);
  assert.deepEqual(result.customer.address, { city: 'Shenzhen', zip: '518000' });
});

test('nested deletion removes only the addressed leaf', () => {
  const result = apply(baseMessage(), [del(P.zip)]);
  assert.deepEqual(result.customer.address, { city: 'Shanghai' });
});

test('unknown field inside a set record value is rejected', () => {
  assert.throws(
    () => apply(baseMessage(), [set('customer', { name: 'X', age: 1, rogue: true })]),
    { code: C.SCHEMA_VIOLATION },
  );
});

test('string-keyed map: ordinary and escaped keys', () => {
  const result = apply(baseMessage(), [
    set(P.labelsEnv, 'new-prod'),
    set(P.labelsDot, 'updated-dot'),
    set(P.labelsBackslash, 'updated-bs'),
  ]);
  assert.equal(result.labels.env, 'new-prod');
  assert.equal(result.labels['a.b'], 'updated-dot');
  assert.equal(result.labels['back\\slash'], 'updated-bs');
});

test('bracket spelling addresses the same escaped map key', () => {
  const patch = makePatch([set('labels["a.b"]', 'bracket-wins')]);
  const result = applyPatch(baseMessage(), patch, schema);
  assert.equal(result.labels['a.b'], 'bracket-wins');
});

test('map of records: deep paths and new entries are created', () => {
  const result = apply(baseMessage(), [
    set(P.itemsSku1Qty, 9),
    set(P.itemsWeirdQty, 7),
    set('items.new-one.qty', 3),
    set('items.new-one.sku', 'N-1'),
  ]);
  assert.equal(result.items.sku1.qty, 9);
  assert.equal(result.items.sku1.sku, 'A-1');
  assert.equal(result.items['weird.key'].qty, 7);
  assert.deepEqual(result.items['new-one'], { qty: 3, sku: 'N-1' });
});

test('map value type violations are rejected', () => {
  assert.throws(() => apply(baseMessage(), [set(P.labelsEnv, 42)]), { code: C.SCHEMA_VIOLATION });
  assert.throws(() => apply(baseMessage(), [set(P.itemsSku1Qty, 'many')]), { code: C.SCHEMA_VIOLATION });
});

test('declared numbered extension fields are addressed by #number and validated', () => {
  const result = apply(baseMessage(), [
    set(P.ext101, 'new-top-ext'),
    set(P.ext102, 7),
    set(P.customerExt, 'new-cust-ext'),
  ]);
  assert.equal(result[101], 'new-top-ext');
  assert.equal(result[102], 7);
  assert.equal(result.customer[201], 'new-cust-ext');
  assert.throws(() => apply(baseMessage(), [set(P.ext102, 'not-number')]), { code: C.SCHEMA_VIOLATION });
});

test('undeclared numbered extensions are opaque and accepted on write', () => {
  const result = apply(baseMessage(), [set(P.ext999, { replacement: [1, 2] })]);
  assert.deepEqual(result[999], { replacement: [1, 2] });
});

test('all unknown extensions survive unrelated patches and branch switches verbatim', () => {
  const base = baseMessage();
  const result = apply(base, [
    set(P.eventId, 'evt-2'),
    set(P.imageUrl, 'https://img.example/x.png'),
    set(P.imageWidth, 1024),
    set(P.imageHeight, 768),
  ]);
  // Declared + undeclared numbered extensions at root and inside customer.
  assert.equal(result[101], 'top-ext');
  assert.equal(result[102], 42);
  assert.deepEqual(result[999], { opaque: true, nested: [1, 'x', { keep: true }] });
  assert.equal(result.customer[201], 'cust-ext');
  // The switched-away text branch is gone; everything else remains.
  assert.deepEqual(result.payload, { image: { url: 'https://img.example/x.png', width: 1024, height: 768 } });
  assert.deepEqual(result.customer, base.customer);
  assert.deepEqual(result.labels, base.labels);
  assert.deepEqual(result.items, base.items);
});

test('oneof switch via new-branch deep paths clears the old branch only', () => {
  const base = baseMessage();
  const result = apply(base, [
    set(P.imageUrl, 'u'),
    set(P.imageWidth, 800),
    set(P.imageHeight, 600),
  ]);
  assert.deepEqual(result.payload, { image: { url: 'u', width: 800, height: 600 } });
  // Old branch data does not leak anywhere; base itself is untouched.
  assert.deepEqual(base.payload, { text: { content: 'hello', lang: 'en' } });
});

test('oneof switch via whole branch record replacement', () => {
  const result = apply(baseMessage(), [
    set(P.imageBranch, { url: 'u2', width: 1, height: 2 }),
  ]);
  assert.deepEqual(result.payload, { image: { url: 'u2', width: 1, height: 2 } });
});

test('oneof switch expressed as explicit old-branch delete plus new-branch set', () => {
  const result = apply(baseMessage(), [
    del(P.textBranch),
    set(P.fileBranch, { name: 'doc.pdf', size: 12 }),
  ]);
  assert.deepEqual(result.payload, { file: { name: 'doc.pdf', size: 12 } });
});

test('deleting the active branch root leaves an empty oneof container', () => {
  const result = apply(baseMessage(), [del(P.textBranch)]);
  assert.deepEqual(result.payload, {});
  assert.equal(Object.hasOwn(result.payload, 'text'), false);
});

test('deleting a leaf inside the active branch keeps the branch record', () => {
  const result = apply(baseMessage(), [del(P.textLang)]);
  assert.deepEqual(result.payload, { text: { content: 'hello' } });
});

test('a patch addressing two branches follows mask order (last branch wins)', () => {
  const first = apply(baseMessage(), [
    set(P.textContent, 'from-text'),
    set(P.imageUrl, 'from-image'),
  ]);
  assert.deepEqual(first.payload, { image: { url: 'from-image' } });

  const reversed = apply(baseMessage(), [
    set(P.imageUrl, 'from-image'),
    set(P.textContent, 'from-text'),
  ]);
  assert.deepEqual(reversed.payload, { text: { content: 'from-text' } });
});

test('interleaving: late write into the old branch re-activates it in mask order', () => {
  // Switch to image first, then write a leaf into the (cleared) text branch.
  const result = apply(baseMessage(), [
    set(P.imageUrl, 'u'),
    set(P.textContent, 'resurrected'),
  ]);
  assert.deepEqual(result.payload, { text: { content: 'resurrected' } });
});

test('parent/child path pairs reject the whole patch (both spellings/orders)', () => {
  const base = baseMessage();
  const cases = [
    makePatch([set('customer', { name: 'X' }), set(P.customerName, 'Y')]),
    makePatch([set(P.customerName, 'Y'), set('customer', { name: 'X' })]),
    makePatch([set('payload', { text: { content: 'z' } }), set(P.textContent, 'q')]),
    makePatch([del('customer'), set(P.customerName, 'Y')]),
    makePatch([set('labels', { a: '1' }), set(P.labelsEnv, '2')]),
  ];
  for (const patch of cases) {
    assert.throws(() => applyPatch(base, patch, schema), { code: C.PARENT_CHILD });
  }
  assert.deepEqual(base.customer.name, 'Ada');
});

test('escaping collision rejects the whole patch', () => {
  const patch = {
    mask: ['labels["a.b"]', P.labelsDot],
    values: { 'labels["a.b"]': 'one', [P.labelsDot]: 'two' },
  };
  assert.throws(() => applyPatch(baseMessage(), patch, schema), { code: C.KEY_COLLISION });
});

test('exact duplicate mask paths reject the patch', () => {
  assert.throws(() => applyPatch(baseMessage(), { mask: [P.version, P.version], values: { [P.version]: 2 } }, schema), {
    code: C.PATH_DUPLICATE,
  });
});

test('syntax and addressability errors reject the patch', () => {
  assert.throws(() => applyPatch(baseMessage(), { mask: ['a..b'] }, schema), { code: C.PATH_SYNTAX });
  assert.throws(() => applyPatch(baseMessage(), { mask: [''] }, schema), { code: C.PATH_EMPTY });
  assert.throws(() => applyPatch(baseMessage(), { mask: ['unknownField'] }, schema), { code: C.PATH_UNKNOWN });
  assert.throws(() => applyPatch(baseMessage(), { mask: ['eventId.foo'] }, schema), { code: C.PATH_TOO_DEEP });
  assert.throws(() => applyPatch(baseMessage(), { mask: ['payload.nope.content'] }, schema), { code: C.PATH_UNKNOWN });
});

test('envelope validation errors', () => {
  assert.throws(() => applyPatch(baseMessage(), null, schema), { code: C.PATCH_NOT_OBJECT });
  assert.throws(() => applyPatch(baseMessage(), { mask: 'version' }, schema), { code: C.MASK_NOT_ARRAY });
  assert.throws(() => applyPatch(baseMessage(), { mask: [P.version], values: [] }, schema), {
    code: C.VALUES_NOT_OBJECT,
  });
  assert.throws(
    () => applyPatch(baseMessage(), { mask: [P.version], values: { [P.eventId]: 'x' } }, schema),
    { code: C.VALUE_WITHOUT_MASK },
  );
  assert.throws(() => applyPatch('not-an-object', makePatch([set(P.version, 2)]), schema), {
    code: C.BASE_INVALID,
  });
  assert.throws(() => applyPatch(baseMessage(), makePatch([set(P.version, 2)]), null), {
    code: C.SCHEMA_VIOLATION,
  });
});

test('patch application is atomic: a later bad op leaves the returned result absent', () => {
  // normalize + pre-checks catch most errors up front; a value error at apply
  // time still only mutates a discarded clone.
  const base = baseMessage();
  const patch = makePatch([set(P.eventId, 'ok'), set(P.version, 'bad-type')]);
  assert.throws(() => applyPatch(base, patch, schema), { code: C.SCHEMA_VIOLATION });
  assert.deepEqual(base, baseMessage());
});

test('null/undefined base is treated as an empty message and top-level sets build it', () => {
  const result = applyPatch(null, makePatch([set(P.eventId, 'new'), set(P.version, 1)]), schema);
  assert.deepEqual(result, { eventId: 'new', version: 1 });
});

test('empty mask is a valid identity patch returning a deep clone', () => {
  const base = baseMessage();
  const result = applyPatch(base, { mask: [] }, schema);
  assert.deepEqual(result, base);
  assert.notEqual(result, base);
});

test('patch values are cloned so later patch mutation cannot affect the result', () => {
  const value = { url: 'u', width: 1 };
  const patch = makePatch([set(P.imageBranch, value)]);
  const result = applyPatch(baseMessage(), patch, schema);
  value.width = 999;
  assert.equal(result.payload.image.width, 1);
});

test('delete of a missing map-entry subtree is idempotent and still returns a valid message', () => {
  const result = applyPatch(baseMessage(), makePatch([del('items.missing.qty'), del(P.customerExt)]), schema);
  assert.equal(Object.hasOwn(result.customer, 201), false);
  assert.equal(Object.hasOwn(result.items, 'missing'), false);
  assert.equal(result.eventId, 'evt-1');
});

test('whole-oneof replacement with two branches is rejected', () => {
  assert.throws(
    () =>
      applyPatch(baseMessage(), {
        mask: ['payload'],
        values: { payload: { text: { content: 'a' }, image: { url: 'b' } } },
      }, schema),
    { code: C.SCHEMA_VIOLATION },
  );
});

test('numeric-looking keys inside set records are treated as extensions', () => {
  const result = apply(baseMessage(), [
    set('customer', { name: 'New', age: 1, address: { city: 'C', zip: 'Z' }, 303: { raw: true } }),
  ]);
  assert.deepEqual(result.customer[303], { raw: true });
});
