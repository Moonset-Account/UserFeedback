import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  buildBatchView,
  createStore,
  isRecordActive,
  listBatches,
} from '../src/index.mjs';

const baseInput = () => ({
  accounts: [
    { id: 'acct-1' },
    { id: 'acct-2' },
    { id: 'acct-deprecated', deprecated: true },
  ],
  subjects: [{ id: 'subj-a' }, { id: 'subj-b' }],
  records: [
    { id: 'r1', accountId: 'acct-1', subjectId: 'subj-a', batch: 'B1', expiresAt: 100 },
    { id: 'r2', accountId: 'acct-2', subjectId: 'subj-b', batch: 'B1', expiresAt: 100 },
    { id: 'r3', accountId: 'acct-deprecated', subjectId: 'subj-a', batch: 'B1', expiresAt: 100 },
  ],
});

test('createStore rejects malformed input', () => {
  assert.throws(() => createStore({ accounts: [{ id: '' }] }), /non-empty string/);
  assert.throws(() => createStore({ accounts: [{ id: 'x' }, { id: 'x' }] }), /duplicate account/);
  assert.throws(() => createStore({ accounts: [{ id: 'x' }], subjects: [{ id: 'x' }, { id: 'x' }] }), /duplicate subject/);
  assert.throws(
    () => createStore({
      accounts: [{ id: 'x' }],
      subjects: [{ id: 'y' }],
      records: [{ id: 'r', accountId: 'x', subjectId: 'y', batch: 'B', expiresAt: -1 }],
    }),
    /expiresAt/,
  );
  assert.throws(
    () => createStore({
      accounts: [{ id: 'x' }],
      subjects: [{ id: 'y' }],
      records: [{ id: 'r', accountId: 'ghost', subjectId: 'y', batch: 'B', expiresAt: 1 }],
    }),
    /unknown account/,
  );
  assert.throws(
    () => createStore({
      accounts: [{ id: 'x' }],
      subjects: [{ id: 'y' }],
      records: [{ id: 'r', accountId: 'x', subjectId: 'ghost', batch: 'B', expiresAt: 1 }],
    }),
    /unknown subject/,
  );
  assert.throws(
    () => createStore({
      accounts: [{ id: 'x' }],
      subjects: [{ id: 'y' }],
      records: [
        { id: 'r', accountId: 'x', subjectId: 'y', batch: 'B', expiresAt: 1 },
        { id: 'r', accountId: 'x', subjectId: 'y', batch: 'B', expiresAt: 2 },
      ],
    }),
    /duplicate record id/,
  );
});

test('isRecordActive boundary: active strictly before expiresAt', () => {
  const record = { expiresAt: 100 };
  assert.equal(isRecordActive(record, 0), true);
  assert.equal(isRecordActive(record, 99), true);
  assert.equal(isRecordActive(record, 100), false);
  assert.equal(isRecordActive(record, 101), false);
  assert.throws(() => isRecordActive(record, -1), /non-negative safe integer/);
});

test('listBatches preserves first-appearance order', () => {
  const store = createStore({
    accounts: [{ id: 'x' }, { id: 'y' }],
    subjects: [{ id: 's' }],
    records: [
      { id: 'r1', accountId: 'x', subjectId: 's', batch: 'B2', expiresAt: 10 },
      { id: 'r2', accountId: 'y', subjectId: 's', batch: 'B1', expiresAt: 10 },
      { id: 'r3', accountId: 'x', subjectId: 's', batch: 'B2', expiresAt: 10 },
    ],
  });
  assert.deepEqual(listBatches(store), ['B2', 'B1']);
});

test('buildBatchView excludes deprecated accounts and expired records', () => {
  const store = createStore(baseInput());

  const active = buildBatchView(store, 'B1', 50);
  assert.deepEqual(active.left, ['acct-1', 'acct-2']);
  assert.deepEqual(active.adj.get('acct-1'), ['subj-a']);
  assert.ok(!active.adj.has('acct-deprecated'));
  assert.deepEqual(active.recordIds.get('acct-1 subj-a'), ['r1']);

  const expired = buildBatchView(store, 'B1', 100);
  assert.deepEqual(expired.adj.get('acct-1'), []);
});

test('duplicate active records back one edge; expiry of one leaves the edge in place', () => {
  const store = createStore({
    accounts: [{ id: 'x' }],
    subjects: [{ id: 's' }, { id: 't' }],
    records: [
      { id: 'r1', accountId: 'x', subjectId: 's', batch: 'B', expiresAt: 100 },
      { id: 'r2', accountId: 'x', subjectId: 's', batch: 'B', expiresAt: 200 },
    ],
  });
  const viewAt150 = buildBatchView(store, 'B', 150);
  assert.deepEqual(viewAt150.adj.get('x'), ['s']);
  assert.deepEqual(viewAt150.recordIds.get('x s'), ['r2']);
});
