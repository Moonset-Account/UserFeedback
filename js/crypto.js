// 本机 HMAC-SHA-256 原语。所有字节处理只发生在内存中；钥匙不可导出。
const enc = new TextEncoder();
const ALGO = { name: 'HMAC', hash: 'SHA-256' };
export const HMAC_BYTE_LENGTH = 32;

export function bytesToHex(bytes) {
  const view = bytes instanceof ArrayBuffer ? new Uint8Array(bytes) : bytes;
  let out = '';
  for (const b of view) out += b.toString(16).padStart(2, '0');
  return out;
}

export function hexToBytes(hex) {
  if (typeof hex !== 'string' || hex.length % 2 !== 0 || !/^[0-9a-fA-F]*$/.test(hex)) {
    throw new TypeError('not a hex string');
  }
  const out = new Uint8Array(hex.length / 2);
  for (let i = 0; i < out.length; i += 1) {
    out[i] = parseInt(hex.slice(i * 2, i * 2 + 2), 16);
  }
  return out;
}

// 生成不可导出的席位钥匙。extractable:false 在创建时锁定，之后无法改为 true。
export async function generateSeatKey() {
  return crypto.subtle.generateKey(ALGO, false, ['sign', 'verify']);
}

// 签名上下文把席位与便笺编号纳入，跨席即便编号相同也不能互相验过。
export function signingContext(seatId, noteId, text) {
  if (typeof seatId !== 'string' || seatId.length === 0) throw new TypeError('seatId required');
  if (typeof noteId !== 'string' || noteId.length === 0) throw new TypeError('noteId required');
  if (typeof text !== 'string') throw new TypeError('text must be a string');
  // 使用 NUL 分隔并对每段做长度前缀式转义，避免字段拼接产生歧义。
  const parts = [seatId, noteId, text];
  return enc.encode(parts.map((p) => `${enc.encode(p).length}:${p}`).join('\u0000'));
}

export async function signText(key, seatId, noteId, text) {
  const sig = await crypto.subtle.sign(ALGO, key, signingContext(seatId, noteId, text));
  return bytesToHex(sig);
}

// 验证一律返回布尔值；畸形输入视为“不通过”而不是抛错，便于防御性处理记录。
export async function verifyText(key, seatId, noteId, text, signatureHex) {
  let sigBytes;
  try {
    sigBytes = hexToBytes(signatureHex);
  } catch {
    return false;
  }
  if (sigBytes.length !== HMAC_BYTE_LENGTH) return false;
  let data;
  try {
    data = signingContext(seatId, noteId, text);
  } catch {
    return false;
  }
  try {
    return await crypto.subtle.verify(ALGO, key, sigBytes, data);
  } catch {
    return false;
  }
}

// 公开指纹：用钥匙对固定标签做 HMAC 后再 SHA-256 截断。单向、不可还原钥匙。
export async function keyFingerprint(key) {
  const tag = await crypto.subtle.sign(ALGO, key, enc.encode('fingerprint:v1'));
  const digest = await crypto.subtle.digest('SHA-256', tag);
  return bytesToHex(new Uint8Array(digest)).slice(0, 24);
}

// 防御性探针：确认钥匙无法导出。返回错误名而非裸字节。
export async function probeExport(seatKey) {
  const results = {};
  for (const format of ['raw', 'pkcs8', 'jwk']) {
    try {
      await crypto.subtle.exportKey(format, seatKey);
      results[format] = 'EXPORTED'; // 不应发生
    } catch (err) {
      results[format] = err?.name || 'Error';
    }
  }
  return results;
}
