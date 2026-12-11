// 发布台核心：浏览器与 Node 共用的纯 ES 模块。
// 设计要点（对应题面）：
//  1. 每份可见文件以 WebCrypto 的 SHA-256 摘要对外表示，另附相对路径与字节长度；
//  2. 对外视图只含 path / bytes / sha256，不含构建根目录、资产 ID、修订号等内部信息；
//  3. 清单指纹 = 各条目「内容摘要 ⊕ 路径盐」的逐字节异或，因而与条目顺序无关；
//     增量发布只对变更文件的内容字节求摘要，其余条目复用缓存，不再送入摘要计算；
//  4. 资产 ID 由 构建 ID + 构建内相对路径 确定性派生，跨轮稳定；
//     修订号在该资产内容摘要变化时单调递增，与长度、显示名无关。

const textEncoder = new TextEncoder();
const SHA256_BYTES = 32;
const HASH_HEX_LENGTH = SHA256_BYTES * 2;

const MAX_BUILD_ID = 64;
const MAX_REL_PATH = 512;
const MAX_DISPLAY_NAME = 128;
const ASSET_ID_HEX = 20;

const BUILD_ID_RE = /^[a-z0-9][a-z0-9._-]*$/;
const CONTROL_RE = /[\u0000-\u001f\u007f]/;

/** 统计真正送入 SHA-256 的字节数：内容字节与元数据字节分开计量。 */
export class ByteMeter {
  constructor() {
    this.totalContentBytes = 0;
    this.totalMetaBytes = 0;
    this.totalDigests = 0;
    this.roundContentBytes = 0;
    this.roundMetaBytes = 0;
    this.roundDigests = 0;
  }

  noteContent(byteLength) {
    this.totalContentBytes += byteLength;
    this.roundContentBytes += byteLength;
  }

  noteMeta(byteLength) {
    this.totalMetaBytes += byteLength;
    this.roundMetaBytes += byteLength;
  }

  noteDigest() {
    this.totalDigests += 1;
    this.roundDigests += 1;
  }

  resetRound() {
    this.roundContentBytes = 0;
    this.roundMetaBytes = 0;
    this.roundDigests = 0;
  }

  /** 清空累计值与本轮值（用于“清空”按钮）。 */
  resetAll() {
    this.totalContentBytes = 0;
    this.totalMetaBytes = 0;
    this.totalDigests = 0;
    this.resetRound();
  }

  snapshot() {
    return {
      totalContentBytes: this.totalContentBytes,
      totalMetaBytes: this.totalMetaBytes,
      totalDigests: this.totalDigests,
      roundContentBytes: this.roundContentBytes,
      roundMetaBytes: this.roundMetaBytes,
      roundDigests: this.roundDigests,
    };
  }
}

export function toHex(bytes) {
  let out = '';
  for (const byte of bytes) out += byte.toString(16).padStart(2, '0');
  return out;
}

export function fromHex(hex) {
  if (typeof hex !== 'string' || hex.length !== HASH_HEX_LENGTH || !/^[0-9a-f]+$/i.test(hex)) {
    throw new Error('摘要必须是 64 位十六进制字符串');
  }
  const bytes = new Uint8Array(SHA256_BYTES);
  for (let i = 0; i < SHA256_BYTES; i += 1) {
    bytes[i] = Number.parseInt(hex.slice(i * 2, i * 2 + 2), 16);
  }
  return bytes;
}

function subtle() {
  const cryptoImpl = globalThis.crypto;
  if (!cryptoImpl || !cryptoImpl.subtle) {
    throw new Error('当前环境不提供 WebCrypto SHA-256（请通过 localhost 或 https 打开）');
  }
  return cryptoImpl.subtle;
}

/** 无计量版本，供页面上的独立复核使用。 */
export async function sha256Hex(bytes) {
  if (!(bytes instanceof Uint8Array)) throw new TypeError('待摘要内容必须是 Uint8Array');
  const digest = await subtle().digest('SHA-256', bytes);
  return toHex(new Uint8Array(digest));
}

async function digestContent(bytes, meter) {
  if (!(bytes instanceof Uint8Array)) throw new TypeError('文件内容必须是 Uint8Array');
  meter.noteContent(bytes.byteLength);
  meter.noteDigest();
  const digest = await subtle().digest('SHA-256', bytes);
  return new Uint8Array(digest);
}

async function digestMeta(text, meter) {
  const bytes = textEncoder.encode(text);
  meter.noteMeta(bytes.byteLength);
  meter.noteDigest();
  const digest = await subtle().digest('SHA-256', bytes);
  return new Uint8Array(digest);
}

export function normalizeBuildId(buildId) {
  if (typeof buildId !== 'string' || buildId.length === 0) {
    throw new Error('构建 ID 必须是非空字符串');
  }
  if (buildId.length > MAX_BUILD_ID) throw new Error('构建 ID 过长');
  if (!BUILD_ID_RE.test(buildId) || buildId.includes('..')) {
    throw new Error('构建 ID 只允许小写字母、数字、点、下划线与连字符');
  }
  return buildId;
}

/** 相对路径只允许 posix 段，拒绝绝对路径、..、反斜杠与控制字符。 */
export function normalizeRelPath(relPath) {
  if (typeof relPath !== 'string' || relPath.length === 0) {
    throw new Error('相对路径必须是非空字符串');
  }
  if (relPath.length > MAX_REL_PATH) throw new Error('相对路径过长');
  if (relPath.startsWith('/')) throw new Error('不允许绝对路径');
  if (/^[A-Za-z]:/.test(relPath)) throw new Error('不允许盘符路径');
  if (relPath.includes('\\')) throw new Error('不允许反斜杠路径');
  if (CONTROL_RE.test(relPath)) throw new Error('相对路径不允许控制字符');
  for (const segment of relPath.split('/')) {
    if (segment.length === 0) throw new Error('相对路径不允许空段');
    if (segment === '.' || segment === '..') throw new Error('相对路径不允许 . 或 .. 段');
  }
  return relPath;
}

export function normalizeDisplayName(displayName) {
  if (displayName === undefined || displayName === null) return null;
  if (typeof displayName !== 'string' || displayName.length === 0) {
    throw new Error('显示名必须是非空字符串');
  }
  if (displayName.length > MAX_DISPLAY_NAME) throw new Error('显示名过长');
  if (CONTROL_RE.test(displayName)) throw new Error('显示名不允许控制字符');
  if (displayName.includes('/') || displayName.includes('\\')) throw new Error('显示名只是标签，不允许路径分隔符');
  return displayName;
}

function basename(relPath) {
  const index = relPath.lastIndexOf('/');
  return index === -1 ? relPath : relPath.slice(index + 1);
}

function xorInto(accumulator, leaf) {
  for (let i = 0; i < SHA256_BYTES; i += 1) accumulator[i] ^= leaf[i];
}

function xorLeaf(digest, salt) {
  const leaf = new Uint8Array(SHA256_BYTES);
  for (let i = 0; i < SHA256_BYTES; i += 1) leaf[i] = digest[i] ^ salt[i];
  return leaf;
}

function publicView(entry, { internal = true } = {}) {
  const base = {
    path: entry.publicPath,
    bytes: entry.length,
    sha256: entry.sha256,
  };
  if (!internal) return base;
  return {
    ...base,
    assetId: entry.assetId,
    revision: entry.revision,
    buildId: entry.buildId,
    relPath: entry.relPath,
    displayName: entry.displayName,
  };
}

export class PublishManifest {
  constructor({ meter = new ByteMeter() } = {}) {
    this.meter = meter;
    this.entries = new Map(); // assetId -> entry
    this.byPublicPath = new Map(); // publicPath -> entry
    this.order = []; // assetId 顺序，可自由调换
    this.aggregate = new Uint8Array(SHA256_BYTES);
    this.history = new Map(); // assetId -> { sha256, revision }，删除后仍保留以维持修订单调
    this.writeQueue = Promise.resolve(); // upsert 内部串行化，见 upsert()
  }

  get size() {
    return this.entries.size;
  }

  get fingerprint() {
    return toHex(this.aggregate);
  }

  resetRound() {
    this.meter.resetRound();
  }

  list() {
    return this.order.map((assetId) => publicView(this.entries.get(assetId)));
  }

  /** 对外视图：只有相对路径、长度、摘要，且按路径排序，便于外部复核。 */
  externalView() {
    return [...this.entries.values()]
      .sort((a, b) => (a.publicPath < b.publicPath ? -1 : a.publicPath > b.publicPath ? 1 : 0))
      .map((entry) => publicView(entry, { internal: false }));
  }

  reverseOrder() {
    this.order.reverse();
    return this;
  }

  setOrder(assetIds) {
    if (!Array.isArray(assetIds)) throw new Error('顺序必须是资产 ID 数组');
    if (assetIds.length !== this.order.length) throw new Error('顺序长度与清单不一致');
    const seen = new Set();
    for (const id of assetIds) {
      if (typeof id !== 'string' || !this.entries.has(id)) throw new Error('顺序中包含未知资产 ID');
      if (seen.has(id)) throw new Error('顺序中包含重复资产 ID');
      seen.add(id);
    }
    this.order = [...assetIds];
    return this;
  }

  /**
   * 写入或更新一份文件。
   * - 内容摘要未变：修订号不变，不触碰清单指纹；
   * - 内容摘要变化（即便长度、显示名不变）：修订号 +1，只对本次内容字节求摘要；
   * - 同路径不同构建：公开路径不同，互不覆盖。
   */
  async upsert({ buildId, relPath, bytes, displayName }) {
    // 串行化：upsert 内部有多次 await；不串行会让同一路径的并发写入各建一条记录。
    const run = () => this.#upsert({ buildId, relPath, bytes, displayName });
    const chained = this.writeQueue.then(run, run);
    // 队列本身吞掉失败，避免一次失败卡死后续写入；调用方仍拿到真实结果。
    this.writeQueue = chained.then(() => undefined, () => undefined);
    return chained;
  }

  async #upsert({ buildId, relPath, bytes, displayName }) {
    const normalizedBuild = normalizeBuildId(buildId);
    const normalizedRel = normalizeRelPath(relPath);
    const normalizedName = normalizeDisplayName(displayName);
    if (!(bytes instanceof Uint8Array)) throw new TypeError('文件内容必须是 Uint8Array');

    const publicPath = `${normalizedBuild}/${normalizedRel}`;
    const length = bytes.byteLength;
    const sha = toHex(await digestContent(bytes, this.meter));
    const existing = this.byPublicPath.get(publicPath);

    if (existing) {
      if (existing.sha256 === sha) {
        if (normalizedName !== null && normalizedName !== existing.displayName) {
          existing.displayName = normalizedName;
        }
        return { status: 'unchanged', entry: publicView(existing) };
      }
      const previous = this.history.get(existing.assetId) || {
        sha256: existing.sha256,
        revision: existing.revision,
      };
      const revision = previous.sha256 === sha ? previous.revision : previous.revision + 1;
      const nextLeaf = xorLeaf(fromHex(sha), existing.salt);
      xorInto(this.aggregate, existing.leaf);
      xorInto(this.aggregate, nextLeaf);
      existing.leaf = nextLeaf;
      existing.sha256 = sha;
      existing.length = length;
      existing.revision = revision;
      if (normalizedName !== null) existing.displayName = normalizedName;
      this.history.set(existing.assetId, { sha256: sha, revision });
      return { status: 'revised', entry: publicView(existing) };
    }

    const assetDigest = await digestMeta(`asset\u0000${normalizedBuild}\u0000${normalizedRel}`, this.meter);
    const assetId = `as_${toHex(assetDigest).slice(0, ASSET_ID_HEX)}`;
    const collision = this.entries.get(assetId);
    if (collision && collision.publicPath !== publicPath) {
      throw new Error('资产 ID 派生冲突，已拒绝写入');
    }
    const salt = await digestMeta(`salt\u0000${assetId}`, this.meter);
    const leaf = xorLeaf(fromHex(sha), salt);
    const previous = this.history.get(assetId);
    const revision = !previous ? 1 : previous.sha256 === sha ? previous.revision : previous.revision + 1;

    const entry = {
      assetId,
      buildId: normalizedBuild,
      relPath: normalizedRel,
      publicPath,
      displayName: normalizedName ?? basename(normalizedRel),
      length,
      sha256: sha,
      revision,
      salt,
      leaf,
    };
    this.entries.set(assetId, entry);
    this.byPublicPath.set(publicPath, entry);
    this.order.push(assetId);
    this.history.set(assetId, { sha256: sha, revision });
    xorInto(this.aggregate, leaf);
    return { status: previous ? (previous.sha256 === sha ? 'restored' : 'revised') : 'added', entry: publicView(entry) };
  }

  /** 删除条目：指纹异或回退，修订历史保留。 */
  remove(publicPath) {
    const entry = this.byPublicPath.get(publicPath);
    if (!entry) return null;
    xorInto(this.aggregate, entry.leaf);
    this.entries.delete(entry.assetId);
    this.byPublicPath.delete(publicPath);
    this.order = this.order.filter((id) => id !== entry.assetId);
    return publicView(entry);
  }
}
