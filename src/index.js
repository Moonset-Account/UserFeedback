// 公开 API 入口：目的地受限的签名代理模型。
// 全部能力仅依赖 Node.js 内置模块与本地合成数据，无第三方依赖、无网络访问。

export {
  SigningProxyModel,
  createSigningProxy,
} from './signing-proxy.js';
export { HostDirectory } from './host-directory.js';
export { SigningProxyError, ERROR_CODES } from './errors.js';
export { normalizePolicy, evaluateHop } from './policy.js';
export {
  canonicalJson,
  sha256Hex,
  keyIdFromPublicKey,
  generateHostKeyPair,
  signMessage,
  verifyMessage,
  attestationSignedMessage,
  verifyAttestation,
} from './crypto.js';
