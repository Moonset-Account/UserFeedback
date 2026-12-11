// 纯 Node 内置能力的最小 PNG 编码器/解析器。
// 只用于生成题面要求的“合成 2 像素宽 PNG”，不读取任何外部素材。
import zlib from 'node:zlib';

const PNG_SIGNATURE = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);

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

function crc32(buffer) {
  let crc = 0xffffffff;
  for (let i = 0; i < buffer.length; i += 1) {
    crc = CRC_TABLE[(crc ^ buffer[i]) & 0xff] ^ (crc >>> 8);
  }
  return (crc ^ 0xffffffff) >>> 0;
}

function makeChunk(type, data) {
  const typeBytes = Buffer.from(type, 'ascii');
  const length = Buffer.alloc(4);
  length.writeUInt32BE(data.length, 0);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(Buffer.concat([typeBytes, data])), 0);
  return Buffer.concat([length, typeBytes, data, crc]);
}

/**
 * 编码一张 8-bit PNG。
 * @param {object} opts
 * @param {number} opts.width  像素宽
 * @param {number} opts.height 像素高
 * @param {Buffer|Uint8Array} opts.pixels 行优先像素
 * @param {2|6} [opts.colorType] 2=RGB(3 通道)，6=RGBA(4 通道)
 * @param {Record<string,string>} [opts.text] 可选 tEXt 元数据（仅 latin1）
 */
export function encodePng({ width, height, pixels, colorType = 2, text = null }) {
  if (!Number.isInteger(width) || !Number.isInteger(height) || width <= 0 || height <= 0) {
    throw new Error(`PNG 尺寸非法: ${width}x${height}`);
  }
  const channels = colorType === 6 ? 4 : 3;
  if (colorType !== 2 && colorType !== 6) {
    throw new Error(`暂只支持 colorType 2/6，收到 ${colorType}`);
  }
  const stride = width * channels;
  const expected = stride * height;
  const pixelBuffer = Buffer.isBuffer(pixels) ? pixels : Buffer.from(pixels);
  if (pixelBuffer.length < expected) {
    throw new Error(`像素数据不足: 需要 ${expected} 字节，实际 ${pixelBuffer.length}`);
  }

  // 每行前加一个 filter 字节 0（None）。
  const raw = Buffer.alloc((stride + 1) * height);
  for (let y = 0; y < height; y += 1) {
    const rowStart = y * (stride + 1);
    raw[rowStart] = 0;
    pixelBuffer.copy(raw, rowStart + 1, y * stride, y * stride + stride);
  }

  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = colorType;
  ihdr[10] = 0; // compression
  ihdr[11] = 0; // filter
  ihdr[12] = 0; // interlace

  const chunks = [PNG_SIGNATURE, makeChunk('IHDR', ihdr)];
  if (text) {
    for (const [keyword, value] of Object.entries(text)) {
      const safeKey = /^[\x20-\x7e]{1,79}$/.test(keyword) ? keyword : 'comment';
      chunks.push(makeChunk('tEXt', Buffer.from(`${safeKey}\0${value}`, 'latin1')));
    }
  }
  chunks.push(makeChunk('IDAT', zlib.deflateSync(raw, { level: 9 })));
  chunks.push(makeChunk('IEND', Buffer.alloc(0)));
  return Buffer.concat(chunks);
}

/** 仅解析 PNG 签名与 IHDR 宽高，用于服务端/测试的防御性校验。 */
export function readPngDimensions(buffer) {
  if (!Buffer.isBuffer(buffer) || buffer.length < 24) {
    throw new Error('响应体不是完整 PNG（长度不足）');
  }
  if (!buffer.subarray(0, 8).equals(PNG_SIGNATURE)) {
    throw new Error('PNG 签名不匹配');
  }
  if (buffer.toString('ascii', 12, 16) !== 'IHDR') {
    throw new Error('PNG 缺少 IHDR 块');
  }
  return {
    width: buffer.readUInt32BE(16),
    height: buffer.readUInt32BE(20),
    bitDepth: buffer[24],
    colorType: buffer[25],
  };
}

export function isTwoPixelWidePng(buffer) {
  try {
    return readPngDimensions(buffer).width === 2;
  } catch {
    return false;
  }
}

// 两个修订版本都严格保持“2 像素宽”，但高度/配色/元数据/字节数不同，
// 以便换修订后能观察到真实正文长度变化且宽度约定不变。
const REVISION_PIXELS = {
  1: {
    width: 2,
    height: 2,
    // 2x2 RGB：朱红 / 琥珀 / 翠绿 / 靛蓝
    pixels: Buffer.from([
      224, 49,  49,   255, 176, 32,
      34, 160, 90,    48,  96, 224,
    ]),
    text: { title: 'synthetic-frame', revision: 'r1', width: '2px' },
  },
  2: {
    width: 2,
    height: 4,
    // 2x4 RGB：青紫条纹，区别于 r1
    pixels: Buffer.from([
      90,  60, 220,   0,  180, 216,
      0,  180, 216,   90,  60, 220,
      240, 200, 60,   240, 120, 60,
      240, 120, 60,   240, 200, 60,
    ]),
    text: { title: 'synthetic-frame', revision: 'r2', width: '2px' },
  },
};

const revisionCache = new Map();

export const REVISION_IDS = [1, 2];

export function revisionSpec(rev) {
  const spec = REVISION_PIXELS[rev];
  if (!spec) throw new Error(`未知修订: ${rev}`);
  return { rev, width: spec.width, height: spec.height };
}

export function revisionPng(rev) {
  const key = Number(rev);
  if (!revisionCache.has(key)) {
    const spec = REVISION_PIXELS[key];
    if (!spec) throw new Error(`未知修订: ${rev}`);
    revisionCache.set(
      key,
      encodePng({ width: spec.width, height: spec.height, pixels: spec.pixels, text: spec.text }),
    );
  }
  return revisionCache.get(key);
}
