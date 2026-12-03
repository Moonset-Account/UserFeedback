import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  applyPatch,
  composePatches,
  composePatchesForBase,
  diffMessages,
  encodePath,
} from '../src/index.js';
import { schema, baseMessage, P, makePatch, set, del } from './fixtures.js';

// Deterministic PRNG so any differential failure is reproducible.
function mulberry32(seed) {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
const randInt = (rng, min, max) => min + Math.floor(rng() * (max - min + 1));
const pick = (rng, arr) => arr[Math.floor(rng() * arr.length)];

function patchFromOps(ops) {
  const seen = new Map();
  for (const op of ops) seen.set(encodePath(op.segs), op); // last wins on duplicate
  const mask = [...seen.keys()];
  const values = {};
  for (const [path, op] of seen) {
    if (op.kind === 'set') values[path] = op.value;
  }
  return { mask, values };
}

// ---------- Hand-written algebraic composition cases ----------

test('composition: same path last write wins', () => {
  const p1 = makePatch([set(P.version, 1)]);
  const p2 = makePatch([set(P.version, 2)]);
  const c = composePatches(p1, p2, schema);
  assert.deepEqual(c.mask, [P.version]);
  assert.equal(c.values[P.version], 2);
  for (const base of [baseMessage(), { eventId: 'x' }, null]) {
    assert.deepEqual(applyPatch(base, c, schema), applyPatch(applyPatch(base, p1, schema), p2, schema));
  }
});

test('composition: earlier whole-record set folds with later deep update', () => {
  const p1 = makePatch([set('customer', { name: 'First', age: 1, address: { city: 'C1', zip: 'Z1' } })]);
  const p2 = makePatch([set(P.customerName, 'Second')]);
  const c = composePatches(p1, p2, schema);
  // The overlap collapses to the ancestor path only.
  assert.deepEqual(c.mask, ['customer']);
  assert.equal(c.values.customer.name, 'Second');
  assert.equal(c.values.customer.age, 1);
  const base = baseMessage();
  assert.deepEqual(applyPatch(base, c, schema), applyPatch(applyPatch(base, p1, schema), p2, schema));
});

test('composition: ancestor delete followed by descendant set builds fresh subtree', () => {
  const p1 = makePatch([del('customer')]);
  const p2 = makePatch([set(P.customerName, 'Reborn')]);
  const c = composePatches(p1, p2, schema);
  assert.deepEqual(c.mask, ['customer']);
  assert.deepEqual(c.values.customer, { name: 'Reborn' });
  const base = baseMessage();
  const once = applyPatch(base, c, schema);
  const twice = applyPatch(applyPatch(base, p1, schema), p2, schema);
  assert.deepEqual(once, twice);
  assert.equal(once.customer.name, 'Reborn');
});

test('composition: later ancestor set overrides earlier descendant writes', () => {
  const p1 = makePatch([set(P.customerName, 'Deep'), set(P.city, 'DeepCity')]);
  const p2 = makePatch([set('customer', { name: 'Whole', age: 9, address: { city: 'W', zip: 'WZ' } })]);
  const c = composePatches(p1, p2, schema);
  assert.deepEqual(c.mask, ['customer']);
  assert.deepEqual(c.values.customer, { name: 'Whole', age: 9, address: { city: 'W', zip: 'WZ' } });
  const base = baseMessage();
  assert.deepEqual(applyPatch(base, c, schema), applyPatch(applyPatch(base, p1, schema), p2, schema));
});

test('composition: ancestor set + later descendant delete folds deletion', () => {
  const p1 = makePatch([set('customer.address', { city: 'C', zip: 'Z' })]);
  const p2 = makePatch([del(P.zip)]);
  const c = composePatches(p1, p2, schema);
  assert.deepEqual(c.mask, ['customer.address']);
  assert.deepEqual(c.values['customer.address'], { city: 'C' });
  const base = baseMessage();
  assert.deepEqual(applyPatch(base, c, schema), applyPatch(applyPatch(base, p1, schema), p2, schema));
});

test('composition: escaped map-key overlap collapses to one canonical path', () => {
  const p1 = makePatch([set(P.labelsDot, 'one')]);
  const p2 = makePatch([set('labels["a.b"]', 'two')]);
  const c = composePatches(p1, p2, schema);
  assert.equal(c.mask.length, 1);
  assert.equal(c.values[c.mask[0]], 'two');
  const base = baseMessage();
  assert.deepEqual(applyPatch(base, c, schema), applyPatch(applyPatch(base, p1, schema), p2, schema));
});

test('composition: extension path overlap composes', () => {
  const p1 = makePatch([set(P.ext999, { v: 1 })]);
  const p2 = makePatch([set(P.ext999, { v: 2 })]);
  const c = composePatches(p1, p2, schema);
  assert.deepEqual(c.mask, ['#999']);
  const base = baseMessage();
  assert.deepEqual(applyPatch(base, c, schema), applyPatch(applyPatch(base, p1, schema), p2, schema));
});

test('composition: sequential oneof switch updates merge in order', () => {
  // p1 switches text -> image; p2 adjusts the new branch.
  const p1 = makePatch([set(P.imageUrl, 'u1')]);
  const p2 = makePatch([set(P.imageWidth, 1024), set(P.imageHeight, 768)]);
  const c = composePatches(p1, p2, schema);
  const base = baseMessage();
  assert.deepEqual(applyPatch(base, c, schema), applyPatch(applyPatch(base, p1, schema), p2, schema));
  assert.deepEqual(applyPatch(base, c, schema).payload, {
    image: { url: 'u1', width: 1024, height: 768 },
  });
});

test('composition: two successive branch switches compose equivalently', () => {
  const p1 = makePatch([set(P.imageUrl, 'u')]); // text -> image
  const p2 = makePatch([set(P.fileName, 'f.doc'), set(P.fileSize, 5)]); // image -> file
  const c = composePatches(p1, p2, schema);
  const bases = [baseMessage(), { ...baseMessage(), payload: { image: { url: 'old' } } }];
  for (const base of bases) {
    assert.deepEqual(applyPatch(base, c, schema), applyPatch(applyPatch(base, p1, schema), p2, schema));
  }
});

// ---------- Base-aware synthesis / diff ----------

test('diffMessages + applyPatch round-trips arbitrary changes', () => {
  const before = baseMessage();
  const after = applyPatch(before, makePatch([
    set(P.eventId, 'evt-9'),
    del(P.active),
    set(P.city, 'Chengdu'),
    set(P.labelsDot, 'dot-new'),
    set(P.imageUrl, 'img'),
    set(P.imageWidth, 1),
    set(P.imageHeight, 2),
    set(P.ext999, { kept: false }),
    del(P.customerExt),
  ]), schema);
  const diff = diffMessages(before, after, schema);
  // Diff is itself a structurally valid, conflict-free patch.
  assert.doesNotThrow(() => applyPatch(before, diff, schema));
  assert.deepEqual(applyPatch(before, diff, schema), after);
});

test('composePatchesForBase gives an exact one-shot patch for branch interleaving', () => {
  const base = baseMessage();
  // Deliberately tricky interleaving: p1 addresses two branches in mask
  // order (image first, text branch root second); p2 clears the text branch.
  const p1 = makePatch([
    set(P.imageUrl, 'u'),
    set(P.textBranch, { content: 'a', lang: 'x' }),
  ]);
  const p2 = makePatch([del(P.textBranch)]);

  const twoStep = applyPatch(applyPatch(base, p1, schema), p2, schema);
  assert.deepEqual(twoStep.payload, {}); // text set last in p1, then deleted

  const oneShot = composePatchesForBase(p1, p2, base, schema);
  const result = applyPatch(base, oneShot, schema);
  assert.deepEqual(result, twoStep);
  // The synthesized patch must be a normal valid mask patch.
  assert.ok(Array.isArray(oneShot.mask));
  assert.doesNotThrow(() => applyPatch(base, oneShot, schema));
});

test('composePatchesForBase is exact across randomized full-feature sequences', () => {
  const rng = mulberry32(20261204);
  for (let trial = 0; trial < 120; trial += 1) {
    const base = trial % 3 === 0 ? baseMessage()
      : trial % 3 === 1 ? { ...baseMessage(), payload: { image: { url: 'b', width: 1, height: 1 } } }
      : { eventId: 'sparse', version: 0 };
    const p1 = randomFullPatch(rng);
    const p2 = randomFullPatch(rng);
    const composed = composePatchesForBase(p1, p2, base, schema);
    const once = applyPatch(base, composed, schema);
    const twice = applyPatch(applyPatch(base, p1, schema), p2, schema);
    assert.deepEqual(once, twice, `base-aware composition mismatch at trial ${trial}`);
  }
});

// ---------- Randomized differential for the static composer ----------
//
// The static composer is the base-independent patch algebra: overlapping
// writes fold last-wins and ancestor overlaps collapse with schema-aware
// merging. We gate the universal equivalence property on SET-only leaf
// patches (the common "several producers update fields" composition case),
// where no delete-created skeleton can make the result base-dependent.
// Mixed delete/branch-interleaving sequences are covered exhaustively by the
// base-aware composition suite below and by the hand-written fold cases.

test('static composePatches matches two ordered SET-only leaf patches (500 trials)', () => {
  const rng = mulberry32(424242);
  const bases = [
    baseMessage(),
    { ...baseMessage(), payload: { image: { url: 'existing', width: 10, height: 20 } } },
    { eventId: 'minimal' },
  ];
  for (let trial = 0; trial < 500; trial += 1) {
    const base = bases[trial % bases.length];
    const p1 = randomLeafPatch(rng, { deletes: false });
    const p2 = randomLeafPatch(rng, { deletes: false });
    let composed;
    try {
      composed = composePatches(p1, p2, schema);
    } catch (cause) {
      assert.fail(`compose threw at trial ${trial}: ${cause.code} ${cause.message}`);
    }
    let once;
    try {
      once = applyPatch(base, composed, schema);
    } catch (cause) {
      assert.fail(`composed patch invalid at trial ${trial}: ${cause.code} ${cause.message}\n${JSON.stringify(composed)}`);
    }
    const twice = applyPatch(applyPatch(base, p1, schema), p2, schema);
    assert.deepEqual(
      once,
      twice,
      `static composition mismatch at trial ${trial}\np1=${JSON.stringify(p1)}\np2=${JSON.stringify(p2)}\nc=${JSON.stringify(composed)}`,
    );
  }
});

test('static compose fold cases with deletes stay equivalent on populated bases', () => {
  const rng = mulberry32(777);
  const base = baseMessage();
  for (let trial = 0; trial < 120; trial += 1) {
    // Build two mixed leaf patches against the fully populated fixture base so
    // every addressed ancestor chain already exists.
    const p1 = randomLeafPatch(rng, { deletes: true });
    const p2 = randomLeafPatch(rng, { deletes: true });
    const c = composePatches(p1, p2, schema);
    const once = applyPatch(base, c, schema);
    const twice = applyPatch(applyPatch(base, p1, schema), p2, schema);
    assert.deepEqual(once, twice, `mixed static mismatch at trial ${trial}`);
  }
});

test('static compose without schema still folds plain tree overlaps', () => {
  const c = composePatches(
    { mask: ['a'], values: { a: { b: 1 } } },
    { mask: ['a.c'], values: { 'a.c': 2 } },
  );
  assert.deepEqual(c.mask, ['a']);
  assert.deepEqual(c.values.a, { b: 1, c: 2 });

  const c2 = composePatches(
    { mask: ['a.b'], values: { 'a.b': 1 } },
    { mask: ['a.b'], values: { 'a.b': 2 } },
  );
  assert.deepEqual(c2.mask, ['a.b']);
  assert.equal(c2.values['a.b'], 2);

  const c3 = composePatches(
    { mask: ['a.b'], values: { 'a.b': 1 } },
    { mask: ['a.c'], values: { 'a.c': 2 } },
  );
  assert.deepEqual(c3.mask.sort(), ['a.b', 'a.c']);
});

// ---------- Random patch generators ----------

const weirdKeys = ['env', 'a.b', 'back\\slash', 'k with space', 'dot.dot', '#hashlike', ''];

function randomLeafOp(rng, allowDelete = true) {
  const choice = rng();
  const key = () => pick(rng, weirdKeys);
  const addr = pick(rng, [
    () => ({ segs: [{ t: 'n', n: 'eventId' }], value: `evt-${randInt(rng, 1, 999)}` }),
    () => ({ segs: [{ t: 'n', n: 'version' }], value: randInt(rng, 0, 20) }),
    () => ({ segs: [{ t: 'n', n: 'active' }], value: rng() < 0.5 }),
    () => ({ segs: [{ t: 'n', n: 'remark' }], value: pick(rng, [null, 'note-a', 'note-b']) }),
    () => ({ segs: [{ t: 'n', n: 'customer' }, { t: 'n', n: 'name' }], value: pick(rng, ['Ada', 'Bob', 'Cleo']) }),
    () => ({ segs: [{ t: 'n', n: 'customer' }, { t: 'n', n: 'age' }], value: randInt(rng, 1, 90) }),
    () => ({ segs: [{ t: 'n', n: 'customer' }, { t: 'n', n: 'address' }, { t: 'n', n: 'city' }], value: pick(rng, ['Shanghai', 'Beijing']) }),
    () => ({ segs: [{ t: 'n', n: 'customer' }, { t: 'n', n: 'address' }, { t: 'n', n: 'zip' }], value: String(randInt(rng, 100000, 999999)) }),
    () => ({ segs: [{ t: 'n', n: 'customer' }, { t: 'x', n: 201 }], value: `cext-${randInt(rng, 1, 9)}` }),
    () => ({ segs: [{ t: 'n', n: 'labels' }, { t: 'n', n: key() }], value: `v-${randInt(rng, 1, 99)}` }),
    () => ({ segs: [{ t: 'n', n: 'items' }, { t: 'n', n: pick(rng, ['sku1', 'weird.key', key()]) }, { t: 'n', n: 'qty' }], value: randInt(rng, 0, 50) }),
    () => ({ segs: [{ t: 'n', n: 'payload' }, { t: 'n', n: 'text' }, { t: 'n', n: 'content' }], value: `text-${randInt(rng, 1, 99)}` }),
    () => ({ segs: [{ t: 'n', n: 'payload' }, { t: 'n', n: 'text' }, { t: 'n', n: 'lang' }], value: pick(rng, ['en', 'zh']) }),
    () => ({ segs: [{ t: 'n', n: 'payload' }, { t: 'n', n: 'image' }, { t: 'n', n: 'url' }], value: `https://img/${randInt(rng, 1, 99)}.png` }),
    () => ({ segs: [{ t: 'n', n: 'payload' }, { t: 'n', n: 'image' }, { t: 'n', n: 'width' }], value: randInt(rng, 1, 4000) }),
    () => ({ segs: [{ t: 'n', n: 'payload' }, { t: 'n', n: 'image' }, { t: 'n', n: 'height' }], value: randInt(rng, 1, 4000) }),
    () => ({ segs: [{ t: 'n', n: 'payload' }, { t: 'n', n: 'file' }, { t: 'n', n: 'name' }], value: `f-${randInt(rng, 1, 9)}.bin` }),
    () => ({ segs: [{ t: 'n', n: 'payload' }, { t: 'n', n: 'file' }, { t: 'n', n: 'size' }], value: randInt(rng, 0, 9999) }),
    () => ({ segs: [{ t: 'x', n: 101 }], value: `ext-${randInt(rng, 1, 9)}` }),
    () => ({ segs: [{ t: 'x', n: 102 }], value: randInt(rng, 0, 1000) }),
    () => ({ segs: [{ t: 'x', n: 999 }], value: { any: randInt(rng, 1, 9), arr: [rng(), rng()] } }),
  ])();
  if (allowDelete && choice < 0.28) return { ...addr, kind: 'del' };
  return { ...addr, kind: 'set' };
}

function randomLeafPatch(rng, { deletes = true } = {}) {
  const count = randInt(rng, 1, 4);
  const ops = [];
  for (let i = 0; i < count; i += 1) ops.push(randomLeafOp(rng, deletes));
  return patchFromOps(ops);
}

// Full-feature generator that may use container/branch-root paths while
// keeping each generated patch internally conflict-free (antichain).
const N = (n) => ({ t: 'n', n });
const X = (n) => ({ t: 'x', n });

function randomFullPatch(rng) {
  const ops = [];
  const count = randInt(rng, 1, 4);
  const thunks = [
    () => randomLeafOp(rng),
    () => randomLeafOp(rng),
    () => randomLeafOp(rng),
    () => randomLeafOp(rng),
    () => randomLeafOp(rng),
    () => randomLeafOp(rng),
    () => ({ segs: [N('payload'), N('text')], kind: 'set', value: { content: `c${randInt(rng, 0, 99)}`, lang: pick(rng, ['en', 'zh']) } }),
    () => ({ segs: [N('payload'), N('image')], kind: 'set', value: { url: `u${randInt(rng, 0, 99)}`, width: randInt(rng, 1, 100), height: randInt(rng, 1, 100) } }),
    () => ({ segs: [N('payload'), N('file')], kind: 'set', value: { name: `f${randInt(rng, 0, 99)}`, size: randInt(rng, 1, 999) } }),
    () => ({ segs: [N('customer')], kind: 'set', value: { name: `N${randInt(rng, 0, 99)}`, age: randInt(rng, 1, 90), address: { city: pick(rng, ['C', 'S']), zip: String(randInt(rng, 100000, 999999)) }, 201: `e${randInt(rng, 0, 9)}` } }),
    () => ({ segs: [N('payload')], kind: 'set', value: rng() < 0.5 ? { text: { content: 'whole-text', lang: 'en' } } : { image: { url: 'whole-img', width: 1, height: 1 } } }),
    () => ({ segs: [N('payload')], kind: 'del' }),
    () => ({ segs: [N('customer')], kind: 'del' }),
    () => ({ segs: [N('payload'), N('text')], kind: 'del' }),
    () => ({ segs: [N('payload'), N('image')], kind: 'del' }),
    () => ({ segs: [N('customer'), X(201)], kind: rng() < 0.5 ? 'del' : 'set', value: `cext${randInt(rng, 0, 9)}` }),
  ];
  const prefix = (x, y) => x.length <= y.length && x.every((s, i) => s.t === y[i].t && (s.t === 'x' ? s.n === y[i].n : s.n === y[i].n));
  const conflicts = (a, b) => prefix(a.segs, b.segs) || prefix(b.segs, a.segs);
  for (let i = 0; i < count; i += 1) {
    const op = thunks[Math.floor(rng() * thunks.length)]();
    if (!ops.some((o) => conflicts(o, op))) ops.push(op);
  }
  return patchFromOps(ops);
}
