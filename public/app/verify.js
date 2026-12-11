import { notePayload, NOTE_ALLOWED_FIELDS } from './canonical.js';

const textEncoder = new TextEncoder();

export function base64UrlToBytes(input) {
  if (typeof input !== 'string' || !/^[A-Za-z0-9_-]*$/.test(input)) {
    throw new Error('非法的 base64url 数据');
  }
  const padded = input.replace(/-/g, '+').replace(/_/g, '/');
  const padding = (4 - (padded.length % 4)) % 4;
  const binary = atob(padded + '='.repeat(padding));
  const out = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) out[i] = binary.charCodeAt(i);
  return out;
}

export function bytesToBase64Url(bytes) {
  let binary = '';
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

// 指纹 = base64url(SHA-256(未压缩 P-256 公钥点 0x04||X||Y))，截取 16 字节便于展示。
export async function fingerprintOfJwk(jwk) {
  if (!jwk || jwk.kty !== 'EC' || jwk.crv !== 'P-256') throw new Error('公钥不是 P-256 EC 密钥');
  const x = base64UrlToBytes(jwk.x);
  const y = base64UrlToBytes(jwk.y);
  if (x.length !== 32 || y.length !== 32) throw new Error('P-256 公钥坐标长度非法');
  const point = new Uint8Array(65);
  point[0] = 0x04;
  point.set(x, 1);
  point.set(y, 33);
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', point));
  return bytesToBase64Url(digest.slice(0, 16));
}

function assertPlainObject(value, label) {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) {
    throw new Error(`${label} 必须是 JSON 对象`);
  }
}

// 严格白名单：便笺里出现任何未声明字段都视为被污染，直接拒绝。
export function validateNoteShape(note) {
  assertPlainObject(note, '便笺');
  const extra = Object.keys(note).filter((k) => !NOTE_ALLOWED_FIELDS.includes(k));
  if (extra.length) throw new Error(`便笺含未知字段：${extra.join(',')}`);
  for (const field of NOTE_ALLOWED_FIELDS) {
    if (!(field in note)) throw new Error(`便笺缺字段：${field}`);
  }
  for (const field of ['id', 'v', 'institution', 'edition', 'messageNo', 'body', 'keyFingerprint', 'signature']) {
    if (typeof note[field] !== 'string') throw new Error(`字段 ${field} 必须是字符串`);
  }
  if (!/^[A-Za-z0-9._-]{1,64}$/.test(note.institution)) throw new Error('机构标识非法');
  if (!/^[A-Za-z0-9._-]{1,32}$/.test(note.edition)) throw new Error('版次标识非法');
  if (!/^\d{1,12}$/.test(note.messageNo)) throw new Error('消息编号非法');
  if (note.body.length > 4096) throw new Error('正文超长');
  if (!/^[A-Za-z0-9_-]{20,64}$/.test(note.keyFingerprint)) throw new Error('指纹格式非法');
  if (!/^[A-Za-z0-9_-]+$/.test(note.signature)) throw new Error('签名格式非法');
  return note;
}

export function validateKeyPackage(pkg) {
  assertPlainObject(pkg, '公开验证资料');
  const allowed = ['institution', 'keyFingerprint', 'jwk', 'certificate'];
  const extra = Object.keys(pkg).filter((k) => !allowed.includes(k));
  if (extra.length) throw new Error(`验证资料含未知字段：${extra.join(',')}`);
  for (const field of allowed) {
    if (!(field in pkg)) throw new Error(`验证资料缺字段：${field}`);
  }
  if (typeof pkg.institution !== 'string' || !/^[A-Za-z0-9._-]{1,64}$/.test(pkg.institution)) {
    throw new Error('验证资料机构标识非法');
  }
  if (typeof pkg.keyFingerprint !== 'string' || !/^[A-Za-z0-9_-]{16,64}$/.test(pkg.keyFingerprint)) {
    throw new Error('验证资料指纹非法');
  }
  if (typeof pkg.certificate !== 'string') throw new Error('证书字段必须是字符串');
  assertPlainObject(pkg.jwk, 'JWK');
  return pkg;
}

async function importVerifyKey(jwk) {
  return crypto.subtle.importKey(
    'jwk',
    { kty: jwk.kty, crv: jwk.crv, x: jwk.x, y: jwk.y, ext: true },
    { name: 'ECDSA', namedCurve: 'P-256' },
    false,
    ['verify'],
  );
}

// 返回 { ok:true } 或抛出带中文原因的 Error。
export async function verifyNote(note, keyPackage) {
  validateNoteShape(note);
  validateKeyPackage(keyPackage);

  if (note.institution !== keyPackage.institution) {
    throw new Error('便笺机构与验证资料不一致');
  }
  if (note.keyFingerprint !== keyPackage.keyFingerprint) {
    throw new Error('便笺指纹与验证资料不一致');
  }
  const derived = await fingerprintOfJwk(keyPackage.jwk);
  if (derived !== keyPackage.keyFingerprint) {
    throw new Error('验证资料自身指纹不匹配（公钥被替换）');
  }

  const signature = base64UrlToBytes(note.signature);
  if (signature.length !== 64) throw new Error('签名长度不是 64 字节原始 r||s');

  let key;
  try {
    key = await importVerifyKey(keyPackage.jwk);
  } catch {
    throw new Error('公钥无法导入');
  }

  const payload = textEncoder.encode(notePayload(note));
  const ok = await crypto.subtle.verify(
    { name: 'ECDSA', hash: 'SHA-256' },
    key,
    signature,
    payload,
  );
  if (!ok) throw new Error('签名与正文/编号不符');
  return { ok: true, payloadEncoding: 'utf-8', signatureEncoding: 'raw-r||s' };
}
