// 纯逻辑层测试：在 Node 中用同一份源码（WebCrypto）驱动，不依赖浏览器。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  signText,
  verifyText,
  generateSeatKey,
  keyFingerprint,
  probeExport,
  signingContext,
  hexToBytes,
  bytesToHex,
} from '../js/crypto.js';
import {
  signNote,
  verifyNote,
  buildSeat,
  validateNoteId,
  validateText,
  normalizeNoteInput,
  SEAT_IDS,
} from '../js/model.js';

const seatA = await buildSeat('seat-alpha');
const seatB = await buildSeat('seat-beta');

// 浏览器名为 InvalidAccessError，Node 的 WebCrypto 实现名为 InvalidAccessException；
// 两者都表示“钥匙不可导出”，测试接受这两种规范内/实现内的名称。
const NOT_EXPORTABLE = /^InvalidAccess(Error|Exception)$/;

test('生成的两席钥匙均不可导出（raw/pkcs8/jwk）', async () => {
  for (const seat of [seatA, seatB]) {
    const probe = await probeExport(seat.key);
    assert.match(probe.raw, NOT_EXPORTABLE);
    assert.match(probe.pkcs8, NOT_EXPORTABLE);
    assert.match(probe.jwk, NOT_EXPORTABLE);
    assert.equal(seat.extractable, false);
  }
});

test('extractable 为 false 的钥匙在导出后被拒绝，换不回字节', async () => {
  assert.equal(seatA.key.extractable, false);
  await assert.rejects(
    () => crypto.subtle.exportKey('raw', seatA.key),
    (err) => NOT_EXPORTABLE.test(err.name),
  );
});

test('两席指纹互不相同，且不泄露密钥材料', async () => {
  const a = await keyFingerprint(seatA.key);
  const b = await keyFingerprint(seatB.key);
  assert.notEqual(a, b);
  assert.match(a, /^[0-9a-f]{24}$/);
});

test('同一编号同一正文，两席签名不同', async () => {
  const text = '同一串 UTF-8 正文 ✓';
  const noteA = await signNote(seatA, 'NOTE-001', text);
  const noteB = await signNote(seatB, 'NOTE-001', text);
  assert.equal(noteA.signature.length, 64);
  assert.notEqual(noteA.signature, noteB.signature);
});

test('本席签验通过，跨席不通过（即便编号与正文一致）', async () => {
  const text = '跨席校验用正文';
  const noteA = await signNote(seatA, 'NOTE-002', text);
  const noteB = await signNote(seatB, 'NOTE-002', text);

  assert.equal((await verifyNote(seatA, noteA)).ok, true);
  assert.equal((await verifyNote(seatB, noteA)).ok, false);
  assert.equal((await verifyNote(seatB, noteB)).ok, true);
  assert.equal((await verifyNote(seatA, noteB)).ok, false);
});

test('同钥匙但编号不同时也不能互验', async () => {
  const note = await signNote(seatA, 'NOTE-003', '正文');
  const tampered = { ...note, id: 'NOTE-004' };
  assert.equal((await verifyNote(seatA, tampered)).ok, false);
});

test('正文被改动后验签失败', async () => {
  const note = await signNote(seatA, 'NOTE-005', '原始正文');
  assert.equal((await verifyNote(seatA, { ...note, text: '被篡改的正文' })).ok, false);
});

test('畸形签名一律按不通过处理，不抛错', async () => {
  const note = await signNote(seatA, 'NOTE-006', '正文');
  for (const sig of ['', 'zz', 'abc', '00'.repeat(31), note.signature.slice(0, 63), null, 12345]) {
    const out = await verifyNote(seatA, { ...note, signature: sig });
    assert.equal(out.ok, false);
  }
});

test('签名长度恒为 32 字节（64 位十六进制）', async () => {
  const note = await signNote(seatA, 'NOTE-007', '任意字节序列');
  assert.equal(bytesToHex(hexToBytes(note.signature)).length, 64);
});

test('编号与正文的边界校验', () => {
  assert.equal(validateNoteId('').ok, false);
  assert.equal(validateNoteId('   ').ok, false);
  assert.equal(validateNoteId('x'.repeat(64)).ok, true);
  assert.equal(validateNoteId('x'.repeat(65)).ok, false);
  assert.equal(validateNoteId(42).ok, false);

  assert.equal(validateText('').ok, false);
  assert.equal(validateText('x').ok, true);
  assert.equal(validateText('x'.repeat(8192)).ok, true);
  assert.equal(validateText('x'.repeat(8193)).ok, false);
  assert.equal(validateText(null).ok, false);
  assert.equal(validateText(123).ok, false);
});

test('编号首尾空白会被裁剪', () => {
  const n = normalizeNoteInput('  NOTE-008  ', '正文');
  assert.equal(n.ok, true);
  assert.equal(n.value.noteId, 'NOTE-008');
});

test('字段拼接无歧义：相邻字段重排后上下文不同', () => {
  const c1 = signingContext('ab', 'c', 'x');
  const c2 = signingContext('a', 'bc', 'x');
  assert.notEqual(bytesToHex(c1), bytesToHex(c2));
});

test('座位白名单拒绝未知席位', async () => {
  await assert.rejects(() => buildSeat('seat-unknown'), /unknown seat/);
  assert.deepEqual(SEAT_IDS, ['seat-alpha', 'seat-beta']);
});

test('各席钥匙彼此独立（同输入不同输出，且不能互相验）', async () => {
  const key = await generateSeatKey();
  assert.equal((await signText(key, 'seat-alpha', 'N', 'hello')).length, 64);
  const sig = await signText(seatA.key, 'seat-alpha', 'N', 'hello');
  const other = await generateSeatKey();
  assert.equal(await verifyText(other, 'seat-alpha', 'N', 'hello', sig), false);
  assert.equal(await verifyText(seatA.key, 'seat-alpha', 'N', 'hello', sig), true);
});
