// 席位与便笺的纯逻辑层：不触碰 DOM，便于在 Node 与浏览器测试中复用。
import { generateSeatKey, signText, verifyText, keyFingerprint, probeExport, HMAC_BYTE_LENGTH } from './crypto.js';

export const SEAT_IDS = ['seat-alpha', 'seat-beta'];
export const SEAT_LABELS = {
  'seat-alpha': '甲席',
  'seat-beta': '乙席',
};

export function createSeatRecord(seatId, key, fingerprint) {
  return {
    seatId,
    key,
    fingerprint,
    algo: 'HMAC-SHA-256',
    extractable: false,
    createdAt: new Date().toISOString(),
  };
}

export async function buildSeat(seatId) {
  if (!SEAT_IDS.includes(seatId)) throw new Error(`unknown seat: ${seatId}`);
  const key = await generateSeatKey();
  const fingerprint = await keyFingerprint(key);
  return createSeatRecord(seatId, key, fingerprint);
}

export function validateNoteId(noteId) {
  const trimmed = typeof noteId === 'string' ? noteId.trim() : '';
  if (!trimmed) return { ok: false, error: '便笺编号不能为空' };
  if (trimmed.length > 64) return { ok: false, error: '便笺编号不得超过 64 字符' };
  return { ok: true, value: trimmed };
}

export function validateText(text) {
  if (typeof text !== 'string') return { ok: false, error: '正文必须是文本' };
  if (text.length === 0) return { ok: false, error: '正文不能为空' };
  if (text.length > 8192) return { ok: false, error: '正文不得超过 8192 字符' };
  return { ok: true, value: text };
}

// 供签名/验证共用的便笺快照，避免把 DOM 值直接带进记录。
export function normalizeNoteInput(noteId, text) {
  const id = validateNoteId(noteId);
  if (!id.ok) return id;
  const body = validateText(text);
  if (!body.ok) return body;
  return { ok: true, value: { noteId: id.value, text: body.value } };
}

export async function signNote(seatRecord, noteId, text) {
  const input = normalizeNoteInput(noteId, text);
  if (!input.ok) throw new Error(input.error);
  if (!seatRecord?.key) throw new Error('席位钥匙缺失');
  const { noteId: id, text: body } = input.value;
  const signature = await signText(seatRecord.key, seatRecord.seatId, id, body);
  return {
    id,
    seatId: seatRecord.seatId,
    text: body,
    algo: 'HMAC-SHA-256',
    signature,
    sigLength: HMAC_BYTE_LENGTH,
    createdAt: new Date().toISOString(),
  };
}

// 验证总是由“当前席位”出发：即便便笺编号一致，他席的钥匙也无法通过。
export async function verifyNote(seatRecord, note) {
  if (!seatRecord?.key) return { ok: false, reason: '席位未解锁或钥匙缺失' };
  if (!note || typeof note !== 'object') return { ok: false, reason: '便笺记录无效' };
  const id = validateNoteId(note.id);
  if (!id.ok) return { ok: false, reason: '便笺编号无效' };
  if (typeof note.text !== 'string' || note.text.length === 0) {
    return { ok: false, reason: '便笺正文无效' };
  }
  const passed = await verifyText(seatRecord.key, seatRecord.seatId, id.value, note.text, note.signature);
  if (!passed) return { ok: false, reason: '签名与本席不匹配' };
  const signedByOwnSeat = note.seatId === seatRecord.seatId;
  return {
    ok: true,
    reason: signedByOwnSeat ? '本席签名可验' : '本席签名可验（记录署名与来源不同，仅按本席上下文校验）',
    ownSeat: signedByOwnSeat,
  };
}

export async function seatExportProbe(seatRecord) {
  return probeExport(seatRecord.key);
}
