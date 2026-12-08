/**
 * 合成地图块（tile）的字节编码与校验。
 *
 * 题面约定：每块有 64 字节内容；同一坐标在不同轮次可能对应旧/新底图版本，
 * 同一 (坐标, 版本) 的 64 字节必须恒定，且显示时逐字节对应当前轮次版本。
 *
 * 64 字节布局（小端）：
 *   0..3   magic        = "TMAP" (0x54 0x4D 0x41 0x50)
 *   4..5   x            Int16LE（网格列，支持负坐标）
 *   6..7   y            Int16LE（网格行，支持负坐标）
 *   8..11  version      UInt32LE（底图版本号）
 *   12..15 length       UInt32LE（固定 64）
 *   16..59 body         44 字节，由 (x,y,version) 确定性伪随机流生成
 *   60..63 crc32        UInt32LE，对 0..59 字节的 CRC32
 *
 * 全部输入均为合成数据，不访问任何外部服务。
 */

export const TILE_BYTE_LENGTH = 64;
export const TILE_MAGIC = new Uint8Array([0x54, 0x4d, 0x41, 0x50]); // "TMAP"

const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let n = 0; n < 256; n += 1) {
    let c = n;
    for (let k = 0; k < 8; k += 1) {
      c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    }
    table[n] = c >>> 0;
  }
  return table;
})();

/** 计算字节数组的标准 CRC32（与 zip/png 一致），返回无符号 32 位整数。 */
export function crc32(bytes) {
  let c = 0xffffffff;
  for (let i = 0; i < bytes.length; i += 1) {
    c = CRC_TABLE[(c ^ bytes[i]) & 0xff] ^ (c >>> 8);
  }
  return (c ^ 0xffffffff) >>> 0;
}

function hashSeed(x, y, version) {
  // FNV-1a 风格字符串哈希 + 两次整数混合，保证 (x,y,version) 不同则种子不同。
  const s = `${x}|${y}|${version}`;
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i += 1) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  h = Math.imul(h ^ (h >>> 16), 0x7feb352d) >>> 0;
  h = Math.imul(h ^ (h >>> 15), 0x846ca68b) >>> 0;
  h ^= h >>> 16;
  return h >>> 0;
}

/** mulberry32 确定性伪随机数发生器。 */
function mulberry32(seed) {
  let a = seed >>> 0;
  return function next() {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function assertInt16(value, name) {
  if (!Number.isInteger(value) || value < -32768 || value > 32767) {
    throw new RangeError(`${name} 必须是 Int16 范围内的整数，收到 ${value}`);
  }
}

function assertUInt32(value, name) {
  if (!Number.isInteger(value) || value < 0 || value > 0xffffffff) {
    throw new RangeError(`${name} 必须是 UInt32 范围内的整数，收到 ${value}`);
  }
}

/**
 * 生成某个 (坐标, 版本) 的标准 64 字节块内容。
 * 同一入参永远返回逐字节相同的结果；不同入参（含不同版本）内容不同。
 */
export function makeTileBytes(x, y, version) {
  assertInt16(x, 'x');
  assertInt16(y, 'y');
  assertUInt32(version, 'version');

  const bytes = new Uint8Array(TILE_BYTE_LENGTH);
  const view = new DataView(bytes.buffer);

  bytes.set(TILE_MAGIC, 0);
  view.setInt16(4, x, true);
  view.setInt16(6, y, true);
  view.setUint32(8, version >>> 0, true);
  view.setUint32(12, TILE_BYTE_LENGTH, true);

  const rand = mulberry32(hashSeed(x, y, version));
  for (let i = 16; i < 60; i += 1) {
    bytes[i] = Math.floor(rand() * 256);
  }

  view.setUint32(60, crc32(bytes.subarray(0, 60)), true);
  return bytes;
}

/**
 * 校验并解析一块字节。返回 { ok, x, y, version, length, reasons }。
 * 不抛异常，便于在显示链路中做逐字节核验。
 */
export function inspectTile(bytes) {
  const reasons = [];
  if (!(bytes instanceof Uint8Array) && !ArrayBuffer.isView(bytes)) {
    return { ok: false, reasons: ['内容不是 TypedArray/Uint8Array'] };
  }
  if (bytes.length !== TILE_BYTE_LENGTH) {
    reasons.push(`长度应为 ${TILE_BYTE_LENGTH}，实际 ${bytes.length}`);
  }
  const head = bytes.subarray(0, 4);
  for (let i = 0; i < 4; i += 1) {
    if (head[i] !== TILE_MAGIC[i]) {
      reasons.push('magic 不匹配（不是 TMAP 合成块）');
      break;
    }
  }
  if (bytes.length >= 64) {
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    const x = view.getInt16(4, true);
    const y = view.getInt16(6, true);
    const version = view.getUint32(8, true);
    const lengthField = view.getUint32(12, true);
    const storedCrc = view.getUint32(60, true);
    const actualCrc = crc32(bytes.subarray(0, 60));
    if (lengthField !== TILE_BYTE_LENGTH) {
      reasons.push(`长度字段应为 ${TILE_BYTE_LENGTH}，实际 ${lengthField}`);
    }
    if (storedCrc !== actualCrc) {
      reasons.push('CRC32 校验失败（内容与坐标/版本不一致或已损坏）');
    }
    return { ok: reasons.length === 0, x, y, version, length: bytes.length, reasons };
  }
  return { ok: false, reasons };
}

/** 逐字节比较两个类数组字节序列。 */
export function bytesEqual(a, b) {
  if (!a || !b) return false;
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i += 1) {
    if (a[i] !== b[i]) return false;
  }
  return true;
}

/** 坐标键：结构化、无歧义（整数网格坐标）。 */
export function coordKey(coord) {
  return `${coord.x},${coord.y}`;
}

/**
 * 缓存主键：坐标 + 版本。
 * 题面约束的去重单位正是“不重复的坐标与版本”，因此缓存必须按此键隔离。
 */
export function tileKey(coord, version) {
  return `${coord.x}:${coord.y}@v${version}`;
}

/** 生成静态图源文件相对路径（与 tools/generate-tiles.js、HttpTileSource 保持一致）。 */
export function tileRelativePath(coord, version) {
  return `tiles/x${coord.x}_y${coord.y}_v${version}.bin`;
}
