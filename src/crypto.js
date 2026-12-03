// 纯本地密码学工具：公钥标识、规范化 JSON、Ed25519 签名/验签、 attestation 校验。
// 仅使用 Node.js 内置 node:crypto，不依赖任何第三方包，也不访问网络。

import {
  createHash,
  generateKeyPairSync,
  sign as cryptoSign,
  verify as cryptoVerify,
} from 'node:crypto';

/**
 * 确定性规范化 JSON：对象键按字典序排序，数组保持顺序。
 * 用于负载摘要、链路摘要与待签名消息，保证不同键顺序得到同一结果。
 * @param {unknown} value
 * @returns {string}
 */
export function canonicalJson(value) {
  if (value === null) return 'null';
  const type = typeof value;
  if (type === 'string') return JSON.stringify(value);
  if (type === 'number' || type === 'boolean') return JSON.stringify(value);
  if (type === 'undefined') return 'null';
  if (type === 'bigint') return JSON.stringify(String(value));
  if (value instanceof Date) return JSON.stringify(value.toISOString());
  if (Array.isArray(value)) {
    return '[' + value.map((item) => canonicalJson(item)).join(',') + ']';
  }
  if (type === 'object') {
    const record = /** @type {Record<string, unknown>} */ (value);
    const keys = Object.keys(record).sort();
    return (
      '{' +
      keys
        .map((key) => JSON.stringify(key) + ':' + canonicalJson(record[key]))
        .join(',') +
      '}'
    );
  }
  throw new TypeError(`canonicalJson: 无法规范化类型 ${type}`);
}

/**
 * @param {string} text
 * @returns {string} 十六进制 SHA-256
 */
export function sha256Hex(text) {
  return createHash('sha256').update(text, 'utf8').digest('hex');
}

/**
 * 由 SPKI DER 公钥派生稳定的公钥标识（身份锚点）。
 * 显示别名可以随意改，而该标识只随底层公钥变化。
 * @param {import('node:crypto').KeyObject} publicKey
 * @returns {string} 形如 `key-<32 hex>`
 */
export function keyIdFromPublicKey(publicKey) {
  const der = publicKey.export({ type: 'spki', format: 'der' });
  const digest = createHash('sha256').update(der).digest('hex');
  return `key-${digest.slice(0, 32)}`;
}

/**
 * 生成一对合成 Ed25519 主机密钥。
 * @param {string} [label] 仅用于测试夹具的人类可读标签
 */
export function generateHostKeyPair(label = 'host') {
  const { publicKey, privateKey } = generateKeyPairSync('ed25519');
  return { keyId: keyIdFromPublicKey(publicKey), label, publicKey, privateKey };
}

/**
 * @param {string} message 已规范化的待签消息
 * @param {import('node:crypto').KeyObject} privateKey Ed25519 私钥
 * @returns {string} base64 签名
 */
export function signMessage(message, privateKey) {
  return cryptoSign(null, Buffer.from(message, 'utf8'), privateKey).toString(
    'base64',
  );
}

/**
 * @param {string} message
 * @param {string} signatureBase64
 * @param {import('node:crypto').KeyObject} publicKey
 * @returns {boolean}
 */
export function verifyMessage(message, signatureBase64, publicKey) {
  try {
    return cryptoVerify(
      null,
      Buffer.from(message, 'utf8'),
      publicKey,
      Buffer.from(signatureBase64, 'base64'),
    );
  } catch {
    return false;
  }
}

/**
 * 从签名制品中重建被签名的规范化消息（与模型 sign() 中的构造保持一致）。
 * @param {Record<string, unknown>} attestation
 * @returns {string}
 */
export function attestationSignedMessage(attestation) {
  return canonicalJson({
    format: attestation.format,
    purpose: attestation.purpose,
    payloadHash: attestation.payloadHash,
    chainDigest: attestation.chainDigest,
    signerKeyId: attestation.signerKeyId,
    issuedAt: attestation.issuedAt,
    nonce: attestation.nonce,
  });
}

/**
 * 用指定公钥校验签名制品。
 * @param {any} attestation 模型返回的签名制品
 * @param {import('node:crypto').KeyObject} publicKey 末跳签名主机公钥
 * @returns {boolean}
 */
export function verifyAttestation(attestation, publicKey) {
  if (!attestation || typeof attestation.signature !== 'string') return false;
  const message = attestationSignedMessage(attestation);
  return verifyMessage(message, attestation.signature, publicKey);
}
