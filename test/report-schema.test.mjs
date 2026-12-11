import test from 'node:test';
import assert from 'node:assert/strict';
import {
  createWireReport,
  pickWireReport,
  serializeWireReport,
  auditOutboundPayloads,
  findForbiddenSecrets,
} from '../shared/report-schema.mjs';
import { DRAFT_CANARIES } from '../shared/fixture-constants.mjs';

test('createWireReport 只接受 fp/entry/正整数 line 并冻结', () => {
  const r = createWireReport({ fp: 'fp-A-1', entry: 'thumb-worker/render', line: 42 });
  assert.deepEqual(Object.keys(r).sort(), ['entry', 'fp', 'line']);
  assert.equal(r.line, 42);
  assert.throws(() => createWireReport({ fp: '', entry: 'e', line: 1 }), /fp/);
  assert.throws(() => createWireReport({ fp: 'f', entry: '', line: 1 }), /entry/);
  assert.throws(() => createWireReport({ fp: 'f', entry: 'e', line: 0 }), /positive integer/);
  assert.throws(() => createWireReport({ fp: 'f', entry: 'e', line: 1.5 }), /positive integer/);
  assert.throws(() => createWireReport({ fp: 'f', entry: 'e', line: '42' }), /positive integer/);
});

test('pickWireReport 白名单剥离 source/stack/draftBody 等多余字段', () => {
  const raw = {
    fp: 'fp-A-7c4a91e0a2',
    entry: 'thumb-worker/renderThumbnail',
    line: 42,
    source: 'function renderThumbnail(...) { ... CANARY_JIA_7f3a91e0a2_PRIVATE_BODY ... }',
    stack: 'Error at thumb-a.bundle.js:42',
    draftBody: '原稿甲全文……',
    extra: 123,
  };
  const picked = pickWireReport(raw);
  assert.equal(picked.ok, true);
  assert.deepEqual(picked.report, { fp: raw.fp, entry: raw.entry, line: 42 });
  assert.deepEqual(picked.droppedKeys.sort(), ['draftBody', 'extra', 'source', 'stack']);
  const text = serializeWireReport(picked.report);
  assert.ok(!text.includes('CANARY_JIA'));
  assert.ok(!text.includes('draftBody'));
  assert.deepEqual(JSON.parse(text), { fp: raw.fp, entry: raw.entry, line: 42 });
});

test('数字字符串行号可被防御性归一为整数；非法记录被拒绝', () => {
  const ok = pickWireReport({ fp: 'f', entry: 'e', line: '42' });
  assert.equal(ok.ok, true);
  assert.equal(ok.report.line, 42);
  const bad = pickWireReport({ fp: 'f', entry: 'e', line: '42.0' });
  assert.equal(bad.ok, false);
  assert.equal(pickWireReport(null).ok, false);
});

test('auditOutboundPayloads 放行干净三字段报告，拦截私有标记与源稿整行', () => {
  const clean = [
    JSON.stringify({ fp: 'fp-A-7c4a91e0a2', entry: 'thumb-worker/renderThumbnail', line: 42 }),
    JSON.stringify({ fp: 'fp-B-2b8d55f7c1', entry: 'main/renderThumbnail', line: 42 }),
  ];
  const good = auditOutboundPayloads(clean, DRAFT_CANARIES, []);
  assert.equal(good.ok, true, JSON.stringify(good.violations));
  assert.equal(good.count, 2);

  const leakCanary = JSON.stringify({ fp: 'x', entry: 'e', line: 1, note: DRAFT_CANARIES[0] });
  const r1 = auditOutboundPayloads([leakCanary], DRAFT_CANARIES, []);
  assert.equal(r1.ok, false);
  assert.ok(r1.violations.some((v) => v.kind === 'canary-leak'));

  const draftLine = 'function renderThumbnail(job) { return runThumbnailStep(\'renderThumbnail\', job); } // 定位锚点 DRAFT-JIA:7';
  const leakBody = JSON.stringify({ fp: 'x', entry: 'e', line: 42, body: draftLine });
  const r2 = auditOutboundPayloads([leakBody], DRAFT_CANARIES, [draftLine + '\n']);
  assert.equal(r2.ok, false);
  assert.ok(r2.violations.some((v) => v.kind === 'draft-body-leak'));

  const extraKeys = JSON.stringify({ fp: 'x', entry: 'e', line: 1, secret: 'y' });
  const r3 = auditOutboundPayloads([extraKeys], DRAFT_CANARIES, []);
  assert.equal(r3.ok, false);
  assert.ok(r3.violations.some((v) => v.kind === 'keys-not-minimal'));
});

test('findForbiddenSecrets 命中两个合成标记', () => {
  assert.deepEqual(findForbiddenSecrets(['x', DRAFT_CANARIES[1]].join('\n'), DRAFT_CANARIES), [DRAFT_CANARIES[1]]);
});
