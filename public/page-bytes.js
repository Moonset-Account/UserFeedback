// 合成图卷页字节：每页固定 1024 字节，页内容只由 (卷号, 页号) 决定。
// 浏览器与测试、Mock 服务端共用这一份生成逻辑，保证“原样”可比对。
export const PAGE_SIZE = 1024;
export const PAGE_COUNT = 64;
export const VOLUME_BYTES = PAGE_SIZE * PAGE_COUNT;
export const HEADER_SIZE = 20; // 4 magic + 8 卷号 + 4 页号 + 4 校验

const MAGIC = 'PGV1';
const VOL_FIELD = 8;
const PAGE_FIELD = 4;
const CHECK_FIELD = 4;

function fnv1a(text) {
  let h = 0x811c9dc5;
  for (let i = 0; i < text.length; i += 1) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return h >>> 0;
}

function xorshift32(seed) {
  let x = (seed || 0x9e3779b9) >>> 0;
  return () => {
    x ^= x << 13;
    x >>>= 0;
    x ^= x >>> 17;
    x ^= x << 5;
    x >>>= 0;
    return x;
  };
}

function writeAscii(bytes, offset, text, width) {
  for (let i = 0; i < width; i += 1) {
    bytes[offset + i] = text.length > i ? text.charCodeAt(i) & 0xff : 0x20;
  }
}

function readAscii(bytes, offset, width) {
  let out = '';
  for (let i = 0; i < width; i += 1) out += String.fromCharCode(bytes[offset + i]);
  return out;
}

function normalizeVolumeId(volumeId) {
  if (typeof volumeId !== 'string' || volumeId.length === 0 || volumeId.length > VOL_FIELD) {
    throw new TypeError(`卷号必须是 1..${VOL_FIELD} 个字符的字符串`);
  }
  if (volumeId.trim() !== volumeId) throw new TypeError('卷号不能包含首尾空白');
  return volumeId;
}

/**
 * 生成一页合成字节。相同 (volumeId, pageNo) 永远得到逐字节相同的结果。
 */
export function buildPage(volumeId, pageNo, pageSize = PAGE_SIZE) {
  normalizeVolumeId(volumeId);
  if (!Number.isInteger(pageNo) || pageNo < 0 || pageNo > 9999) {
    throw new RangeError('页号必须是非负整数且不超过 9999');
  }
  if (!Number.isInteger(pageSize) || pageSize < HEADER_SIZE) {
    throw new RangeError(`页大小必须是不小于 ${HEADER_SIZE} 的整数`);
  }

  const bytes = new Uint8Array(pageSize);
  writeAscii(bytes, 0, MAGIC, 4);
  writeAscii(bytes, 4, volumeId.padEnd(VOL_FIELD, ' ').slice(0, VOL_FIELD), VOL_FIELD);
  writeAscii(bytes, 12, String(pageNo).padStart(PAGE_FIELD, '0'), PAGE_FIELD);

  const rng = xorshift32(fnv1a(`${volumeId}#${pageNo}`));
  let checksum = 0;
  for (let i = HEADER_SIZE; i < pageSize; i += 1) {
    const value = rng() & 0xff;
    bytes[i] = value;
    checksum = (checksum + value) & 0xffff;
  }
  writeAscii(bytes, 16, checksum.toString(16).padStart(CHECK_FIELD, '0').toUpperCase(), CHECK_FIELD);
  return bytes;
}

export function parsePageHeader(bytes) {
  if (!(bytes instanceof Uint8Array) || bytes.byteLength < HEADER_SIZE) {
    return { ok: false, reason: 'too-short', header: null };
  }
  const header = {
    magic: readAscii(bytes, 0, 4),
    volumeId: readAscii(bytes, 4, VOL_FIELD).trimEnd(),
    pageNo: Number(readAscii(bytes, 12, PAGE_FIELD)),
    checksum: readAscii(bytes, 16, CHECK_FIELD).toUpperCase(),
  };
  return { ok: true, reason: null, header };
}

/**
 * 校验一页是否为指定卷、指定页号的完整内容。
 * 返回 {ok, reason, header}，reason 可能是 size/magic/volume/page/checksum。
 */
export function verifyPage(bytes, { volumeId, pageNo, pageSize = PAGE_SIZE }) {
  const parsed = parsePageHeader(bytes);
  if (!(bytes instanceof Uint8Array) || bytes.byteLength !== pageSize) {
    return { ok: false, reason: 'size-mismatch', header: parsed.header };
  }
  if (!parsed.ok) return { ok: false, reason: parsed.reason, header: parsed.header };
  const { header } = parsed;
  if (header.magic !== MAGIC) return { ok: false, reason: 'magic-mismatch', header };
  if (header.volumeId !== volumeId) return { ok: false, reason: 'volume-mismatch', header };
  if (header.pageNo !== pageNo) return { ok: false, reason: 'page-mismatch', header };

  let checksum = 0;
  for (let i = HEADER_SIZE; i < pageSize; i += 1) checksum = (checksum + bytes[i]) & 0xffff;
  if (checksum.toString(16).padStart(CHECK_FIELD, '0').toUpperCase() !== header.checksum) {
    return { ok: false, reason: 'checksum-mismatch', header };
  }
  return { ok: true, reason: null, header };
}

/** 以整页为底，拼出 [start,end) 应有的源字节，供测试和界面做逐字节比对。 */
export function expectedSlice(volumeId, start, end, pageSize = PAGE_SIZE) {
  if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end < start) {
    throw new RangeError('字节区间无效');
  }
  const out = new Uint8Array(end - start);
  const first = Math.floor(start / pageSize);
  const last = Math.ceil(end / pageSize);
  for (let pageNo = first; pageNo < last; pageNo += 1) {
    const page = buildPage(volumeId, pageNo, pageSize);
    const pageStart = pageNo * pageSize;
    const from = Math.max(start, pageStart);
    const to = Math.min(end, pageStart + pageSize);
    out.set(page.subarray(from - pageStart, to - pageStart), from - start);
  }
  return out;
}
