import { validateKeyPackage, fingerprintOfJwk, base64UrlToBytes } from './verify.js';

function certificateBytes(certB64Url) {
  return base64UrlToBytes(certB64Url).length;
}

export class KeyRegistry {
  constructor({ fetchImpl = (...args) => fetch(...args), basePath = '/pub/' } = {}) {
    this.fetchImpl = fetchImpl;
    this.basePath = basePath;
    this.cache = new Map(); // fingerprint -> Promise<package>
    this.ledger = []; // 实际发出的请求与字节数
  }

  // 只按“便笺中实际出现过的指纹”按需下载公开验证资料。
  request(institution, fingerprint) {
    const cacheKey = `${institution}/${fingerprint}`;
    if (this.cache.has(cacheKey)) return this.cache.get(cacheKey);
    const promise = this.#download(institution, fingerprint);
    this.cache.set(cacheKey, promise);
    return promise;
  }

  async #download(institution, fingerprint) {
    const url = `${this.basePath}${encodeURIComponent(institution)}/${encodeURIComponent(fingerprint)}.json`;
    const response = await this.fetchImpl(url, { credentials: 'omit', cache: 'no-store' });
    const ledgerEntry = { url, ok: response.ok, status: response.status, certBytes: 0 };
    this.ledger.push(ledgerEntry);
    if (!response.ok) throw new Error(`公开验证资料下载失败（HTTP ${response.status}）`);
    const pkg = validateKeyPackage(await response.json());
    if (pkg.institution !== institution || pkg.keyFingerprint !== fingerprint) {
      throw new Error('下载到的验证资料与请求的指纹不匹配');
    }
    if ((await fingerprintOfJwk(pkg.jwk)) !== fingerprint) {
      throw new Error('验证资料公钥指纹自检失败');
    }
    ledgerEntry.certBytes = certificateBytes(pkg.certificate);
    return pkg;
  }

  totalCertificateBytes() {
    return this.ledger.reduce((sum, e) => sum + e.certBytes, 0);
  }
}
