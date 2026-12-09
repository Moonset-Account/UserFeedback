// tests/reference-decode.mjs
// 独立于 src/png-credit.js 的 PNG 像素解码器（仅 Node 测试用）：
// 直接串联 IDAT → zlib inflate → 五种反滤波 → PLTE + tRNS 映射，
// 用来与浏览器 Canvas 解码结果、生成器清单里的期望 RGBA 三方对照。
// 仅覆盖本任务合成样例用到的：8×8、位深 8、颜色类型 3（索引色）、无隔行。

import { inflateSync } from 'node:zlib';

export class ReferenceDecodeError extends Error {}

function readU32BE(buf, off) {
  return (
    ((buf[off] << 24) >>> 0)
    | (buf[off + 1] << 16)
    | (buf[off + 2] << 8)
    | buf[off + 3]
  ) >>> 0;
}

function paeth(a, b, c) {
  const p = a + b - c;
  const pa = Math.abs(p - a);
  const pb = Math.abs(p - b);
  const pc = Math.abs(p - c);
  if (pa <= pb && pa <= pc) return a;
  if (pb <= pc) return b;
  return c;
}

/**
 * @param {Uint8Array|Buffer} input PNG 字节
 * @returns {{width:number,height:number,rgba:Uint8Array,indices:Uint8Array,palette:number[][],trns:number[]}}
 */
export function decodeIndexedPngRgba(input) {
  const bytes = input instanceof Uint8Array ? input : new Uint8Array(input);
  const sig = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];
  for (let i = 0; i < 8; i += 1) {
    if (bytes[i] !== sig[i]) throw new ReferenceDecodeError('PNG 签名错误');
  }

  let width = 0;
  let height = 0;
  let bitDepth = 0;
  let colorType = 0;
  let palette = null; // number[][] RGB
  let trns = null; // number[] alpha per palette index
  const idatParts = [];

  let off = 8;
  while (off + 8 <= bytes.length) {
    const len = readU32BE(bytes, off);
    const type = String.fromCharCode(...bytes.subarray(off + 4, off + 8));
    const dataStart = off + 8;
    const data = bytes.subarray(dataStart, dataStart + len);
    const end = dataStart + len + 4;
    if (end > bytes.length) throw new ReferenceDecodeError(`块 ${type} 截断`);

    if (type === 'IHDR') {
      width = readU32BE(data, 0);
      height = readU32BE(data, 4);
      bitDepth = data[8];
      colorType = data[9];
      const compression = data[10];
      const filter = data[11];
      const interlace = data[12];
      if (compression !== 0 || filter !== 0 || interlace !== 0) {
        throw new ReferenceDecodeError('仅支持 compression/filter=0、无隔行');
      }
    } else if (type === 'PLTE') {
      if (len % 3 !== 0) throw new ReferenceDecodeError('PLTE 长度不是 3 的倍数');
      palette = [];
      for (let i = 0; i < len; i += 3) palette.push([data[i], data[i + 1], data[i + 2]]);
    } else if (type === 'tRNS') {
      trns = Array.from(data);
    } else if (type === 'IDAT') {
      idatParts.push(data);
    } else if (type === 'IEND') {
      break;
    }
    off = end;
  }

  if (colorType !== 3) throw new ReferenceDecodeError(`本参考解码器仅支持索引色(colorType=3)，收到 ${colorType}`);
  if (bitDepth !== 8) throw new ReferenceDecodeError(`仅支持 bitDepth=8，收到 ${bitDepth}`);
  if (!palette || palette.length === 0) throw new ReferenceDecodeError('缺少 PLTE');
  if (!width || !height) throw new ReferenceDecodeError('IHDR 尺寸无效');

  const compressed = Buffer.concat(idatParts.map((p) => Buffer.from(p)));
  const raw = inflateSync(compressed);

  const stride = width; // 8-bit 索引：每行 width 字节
  const bpp = 1;
  const expectedRaw = height * (1 + stride);
  if (raw.length !== expectedRaw) {
    throw new ReferenceDecodeError(`反压缩数据长度 ${raw.length} != 期望 ${expectedRaw}`);
  }

  const indices = new Uint8Array(width * height);
  const recon = new Uint8Array(height * stride); // 反滤波后的索引字节
  let srcPos = 0;
  for (let y = 0; y < height; y += 1) {
    const filter = raw[srcPos];
    srcPos += 1; // 每行首字节为滤波器类型
    const rowStart = y * stride;
    const prevRowStart = (y - 1) * stride;
    for (let x = 0; x < stride; x += 1) {
      const rawByte = raw[srcPos];
      srcPos += 1;
      const left = x > 0 ? recon[rowStart + x - 1] : 0;
      const above = y > 0 ? recon[prevRowStart + x] : 0;
      const aboveLeft = y > 0 && x > 0 ? recon[prevRowStart + x - 1] : 0;
      let value;
      switch (filter) {
        case 0: value = rawByte; break;
        case 1: value = (rawByte + left) & 0xff; break;
        case 2: value = (rawByte + above) & 0xff; break;
        case 3: value = (rawByte + ((left + above) >> 1)) & 0xff; break;
        case 4: value = (rawByte + paeth(left, above, aboveLeft)) & 0xff; break;
        default: throw new ReferenceDecodeError(`未知滤波类型 ${filter}（行 ${y}）`);
      }
      recon[rowStart + x] = value;
      indices[y * width + x] = value;
    }
  }

  const rgba = new Uint8Array(width * height * 4);
  for (let p = 0; p < width * height; p += 1) {
    const idx = indices[p];
    const rgb = palette[idx];
    if (!rgb) throw new ReferenceDecodeError(`像素索引 ${idx} 超出 PLTE（${palette.length} 色）`);
    const alpha = trns && idx < trns.length ? trns[idx] : 255;
    rgba[p * 4] = rgb[0];
    rgba[p * 4 + 1] = rgb[1];
    rgba[p * 4 + 2] = rgb[2];
    rgba[p * 4 + 3] = alpha;
  }

  return { width, height, rgba, indices, palette, trns: trns ?? [] };
}

/** 比较两份 RGBA，返回不一致像素数。 */
export function countRgbaMismatches(a, b) {
  let mismatches = 0;
  let first = null;
  const n = Math.min(a.length, b.length);
  for (let i = 0; i < n; i += 1) {
    if (a[i] !== b[i]) {
      mismatches += 1;
      if (!first) first = { offset: i, a: a[i], b: b[i] };
    }
  }
  return { channelDiffs: mismatches, first, lengthEqual: a.length === b.length };
}
