// src/core.js
// 签批层核心（无 DOM 依赖，可同时在浏览器与 Node 中运行）：
//  - 128×128 RGBA 像素缓冲与确定性合成“原有笔迹”底层
//  - 每一笔都是可复述的矩形落印（整数几何 + 颜色）
//  - 命令式撤销/重做历史：撤销后重放，新落印截断旧分支
//  - 逐像素渲染与 diff
//  - 撤销历史的独立紧凑二进制存档（RSG1），上限 24 KiB
//
// 题面背景：若每笔都保存一张 128×128×4 的全帧快照，32 笔 = 32*65536 =
// 2,097,152 字节 = 2 MiB。本实现只保存矩形命令，存档体积约为数百字节。

export const CANVAS_WIDTH = 128;
export const CANVAS_HEIGHT = 128;

export const KIB = 1024;
/** 撤销历史独立存档的硬性上限：24 KiB */
export const ARCHIVE_LIMIT_BYTES = 24 * KIB;

/** RSG1 = Rect Sign-off history v1 */
export const ARCHIVE_MAGIC = Object.freeze(new Uint8Array([0x52, 0x53, 0x47, 0x31]));
export const ARCHIVE_VERSION = 1;
export const ARCHIVE_HEADER_BYTES = 11; // magic4 + version1 + width2 + height2 + count2
export const ARCHIVE_RECORD_BYTES = 13; // type1 + x2 + y2 + w2 + h2 + rgba4

/** 题面流程中“撤销末笔后再做的一笔”（固定新落印，用于验证旧分支不重现） */
export const BRANCH_STAMP = Object.freeze({ x: 10, y: 98, w: 52, h: 14, r: 0x11, g: 0x8a, b: 0xb2, a: 255 });

/** 32 笔场景中被撤销的末笔：唯一颜色、压在主签名笔迹上的固定矩形 */
export const LAST_STAMP_32 = Object.freeze({ x: 40, y: 50, w: 48, h: 26, r: 0xe6, g: 0x39, b: 0x46, a: 255 });

export const PALETTE = Object.freeze([
  '#D7263D', // 红
  '#F46036', // 橙
  '#F2C14E', // 黄
  '#2A9D8F', // 青
  '#264653', // 墨蓝
  '#457B9D', // 蓝
  '#8338EC', // 紫
  '#EF476F', // 品红
  '#06D6A0', // 绿
]);

// ---------------------------------------------------------------------------
// 基础工具
// ---------------------------------------------------------------------------

export function nowMs() {
  if (typeof globalThis !== 'undefined' && globalThis.performance && typeof globalThis.performance.now === 'function') {
    return globalThis.performance.now();
  }
  return Date.now();
}

/** 确定性伪随机数（mulberry32），保证合成输入每次逐字节一致 */
export function mulberry32(seed) {
  let a = seed >>> 0;
  return function next() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function hexToRgba(hex, alpha = 255) {
  let h = String(hex).trim().replace(/^#/, '');
  if (h.length === 3) h = h.split('').map((c) => c + c).join('');
  if (!/^[0-9a-fA-F]{6}$/.test(h)) throw new TypeError(`非法颜色值: ${String(hex)}`);
  const n = Number.parseInt(h, 16);
  return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255, a: alpha };
}

/** 构造一笔矩形落印（扁平 RGBA 字段，便于存档） */
export function rectFromHex(x, y, w, h, hex, alpha = 255) {
  const c = hexToRgba(hex, alpha);
  return { x, y, w, h, r: c.r, g: c.g, b: c.b, a: c.a };
}

export function rgbaToCss(s) {
  return `rgba(${s.r},${s.g},${s.b},${(s.a ?? 255) / 255})`;
}

export function formatBytes(n) {
  if (n < KIB) return `${n} B`;
  if (n < KIB * KIB) return `${(n / KIB).toFixed(2)} KiB`;
  return `${(n / (KIB * KIB)).toFixed(2)} MiB`;
}

// ---------------------------------------------------------------------------
// 像素缓冲与底层“原有笔迹”（合成输入，固定种子，无外部资源）
// ---------------------------------------------------------------------------

export function createBuffer(width, height, background) {
  const buf = new Uint8ClampedArray(width * height * 4);
  if (background) {
    const [br, bg, bb, ba = 255] = background;
    for (let i = 0; i < buf.length; i += 4) {
      buf[i] = br;
      buf[i + 1] = bg;
      buf[i + 2] = bb;
      buf[i + 3] = ba;
    }
  }
  return buf;
}

export function cloneBuffer(buf) {
  return new Uint8ClampedArray(buf);
}

function setOpaquePixel(buf, i, color) {
  buf[i] = color.r;
  buf[i + 1] = color.g;
  buf[i + 2] = color.b;
  buf[i + 3] = color.a ?? 255;
}

/** 距离线段的光栅化（圆头笔迹），按像素中心判定，确定性输出 */
export function paintSegment(buf, width, height, x0, y0, x1, y1, color, thickness) {
  const rad = thickness / 2;
  const minX = Math.max(0, Math.floor(Math.min(x0, x1) - rad - 1));
  const maxX = Math.min(width - 1, Math.ceil(Math.max(x0, x1) + rad + 1));
  const minY = Math.max(0, Math.floor(Math.min(y0, y1) - rad - 1));
  const maxY = Math.min(height - 1, Math.ceil(Math.max(y0, y1) + rad + 1));
  const dx = x1 - x0;
  const dy = y1 - y0;
  const len2 = dx * dx + dy * dy || 1;
  for (let y = minY; y <= maxY; y += 1) {
    for (let x = minX; x <= maxX; x += 1) {
      const px = x + 0.5;
      const py = y + 0.5;
      let t = ((px - x0) * dx + (py - y0) * dy) / len2;
      t = t < 0 ? 0 : t > 1 ? 1 : t;
      const cx = x0 + t * dx;
      const cy = y0 + t * dy;
      const ddx = px - cx;
      const ddy = py - cy;
      if (ddx * ddx + ddy * ddy <= rad * rad) {
        setOpaquePixel(buf, (y * width + x) * 4, color);
      }
    }
  }
}

export function paintPolyline(buf, width, height, points, thickness, color) {
  for (let i = 0; i < points.length - 1; i += 1) {
    paintSegment(buf, width, height, points[i][0], points[i][1], points[i + 1][0], points[i + 1][1], color, thickness);
  }
}

export function fillCircle(buf, width, height, cx, cy, radius, color) {
  const minX = Math.max(0, Math.floor(cx - radius - 1));
  const maxX = Math.min(width - 1, Math.ceil(cx + radius + 1));
  const minY = Math.max(0, Math.floor(cy - radius - 1));
  const maxY = Math.min(height - 1, Math.ceil(cy + radius + 1));
  const r2 = radius * radius;
  for (let y = minY; y <= maxY; y += 1) {
    for (let x = minX; x <= maxX; x += 1) {
      const dx = x + 0.5 - cx;
      const dy = y + 0.5 - cy;
      if (dx * dx + dy * dy <= r2) setOpaquePixel(buf, (y * width + x) * 4, color);
    }
  }
}

function quadraticPoints(p0, p1, p2, steps) {
  const out = [];
  for (let i = 0; i <= steps; i += 1) {
    const t = i / steps;
    const mt = 1 - t;
    out.push([
      mt * mt * p0[0] + 2 * mt * t * p1[0] + t * t * p2[0],
      mt * mt * p0[1] + 2 * mt * t * p1[1] + t * t * p2[1],
    ]);
  }
  return out;
}

/**
 * 生成 128×128 的“原有笔迹”底层（合成数据）：
 * 白纸 + 一条贯穿中部的签名式曲线（第 32 笔正压在其上）+ 下划线花笔 +
 * 顶部五组短促手写字痕 + 两个墨点。固定种子，逐字节可复现。
 */
export function createBaseLayer(width = CANVAS_WIDTH, height = CANVAS_HEIGHT) {
  const data = createBuffer(width, height, [255, 255, 255, 255]);
  const ink = { r: 0x1f, g: 0x2a, b: 0x44, a: 255 }; // #1F2A44 墨蓝
  const rnd = mulberry32(0x517a123);

  // 主签名式笔迹：x=12..116，中心线约在 y=55..72 起伏
  const signature = [];
  for (let x = 12; x <= 116; x += 2) {
    const y = 62 + 13 * Math.sin((x - 12) * 0.105 + 0.7) + (rnd() - 0.5) * 2.2;
    signature.push([x, y]);
  }
  paintPolyline(data, width, height, signature, 3.4, ink);

  // 下划线花笔（二次贝塞尔）
  const underline = quadraticPoints([16, 88], [62, 106], [112, 90], 48);
  paintPolyline(data, width, height, underline, 2.6, ink);

  // 顶部五组短促手写字痕（每组 3 笔：竖、斜、横）
  for (let g = 0; g < 5; g += 1) {
    const gx = 14 + g * 22;
    const j1 = rnd() * 4;
    const j2 = rnd() * 4;
    paintSegment(data, width, height, gx, 26 + j1, gx + 2, 44 + j2, ink, 2.4);
    paintSegment(data, width, height, gx + 8, 24 + rnd() * 4, gx + 6, 46 + rnd() * 4, ink, 2.2);
    paintSegment(data, width, height, gx - 2, 38 + rnd() * 3, gx + 12, 36 + rnd() * 3, ink, 2.0);
  }

  // 两个墨点
  fillCircle(data, width, height, 108, 60, 2.2, ink);
  fillCircle(data, width, height, 20, 70, 1.8, ink);

  return { width, height, data };
}

// ---------------------------------------------------------------------------
// 矩形落印光栅化与整层重放
// ---------------------------------------------------------------------------

/**
 * 在 RGBA 缓冲上盖一个矩形落印（源覆盖合成）。
 * 题面中的色块均为不透明（a=255），此时为直接整像素覆盖；
 * 半透明路径仅用于边界/合成正确性测试。越界部分按画布裁剪。
 */
export function paintRect(buf, width, height, s) {
  if (!s || !Number.isFinite(s.x) || !Number.isFinite(s.y) || !Number.isFinite(s.w) || !Number.isFinite(s.h)) {
    throw new TypeError('矩形落印包含非有限数值');
  }
  const x0 = Math.max(0, Math.trunc(s.x));
  const y0 = Math.max(0, Math.trunc(s.y));
  const x1 = Math.min(width, Math.trunc(s.x) + Math.trunc(s.w));
  const y1 = Math.min(height, Math.trunc(s.y) + Math.trunc(s.h));
  if (x1 <= x0 || y1 <= y0 || s.w <= 0 || s.h <= 0) return;

  const sr = s.r & 255;
  const sg = s.g & 255;
  const sb = s.b & 255;
  const sa = (s.a == null ? 255 : s.a) / 255;

  for (let y = y0; y < y1; y += 1) {
    for (let x = x0; x < x1; x += 1) {
      const i = (y * width + x) * 4;
      if (sa >= 1) {
        buf[i] = sr;
        buf[i + 1] = sg;
        buf[i + 2] = sb;
        buf[i + 3] = 255;
      } else {
        const da = buf[i + 3] / 255;
        const outA = sa + da * (1 - sa);
        if (outA <= 0) continue;
        buf[i] = (sr * sa + buf[i] * da * (1 - sa)) / outA;
        buf[i + 1] = (sg * sa + buf[i + 1] * da * (1 - sa)) / outA;
        buf[i + 2] = (sb * sa + buf[i + 2] * da * (1 - sa)) / outA;
        buf[i + 3] = outA * 255;
      }
    }
  }
}

function baseDataOf(base) {
  if (!base) throw new TypeError('缺少底层笔迹');
  return base instanceof Uint8ClampedArray ? base : base.data;
}

/** 从基准笔迹出发，按顺序重放全部矩形命令，得到当前画面（全新缓冲） */
export function renderStamps(base, stamps, width = CANVAS_WIDTH, height = CANVAS_HEIGHT) {
  const out = cloneBuffer(baseDataOf(base));
  for (let i = 0; i < stamps.length; i += 1) {
    paintRect(out, width, height, stamps[i]);
  }
  return out;
}

/** 逐像素比对两张 RGBA 缓冲，返回失配像素数、首个失配坐标与掩码 */
export function diffBuffers(a, b, width = CANVAS_WIDTH, height = CANVAS_HEIGHT) {
  const totalPixels = width * height;
  const mask = new Uint8Array(totalPixels);
  let mismatchedPixels = 0;
  let firstMismatch = null;
  const pixels = Math.min(a.length, b.length) / 4;
  for (let p = 0; p < pixels; p += 1) {
    const i = p * 4;
    if (a[i] !== b[i] || a[i + 1] !== b[i + 1] || a[i + 2] !== b[i + 2] || a[i + 3] !== b[i + 3]) {
      mismatchedPixels += 1;
      mask[p] = 1;
      if (!firstMismatch) firstMismatch = { x: p % width, y: Math.floor(p / width), index: p };
    }
  }
  return { mismatchedPixels, totalPixels, firstMismatch, mask };
}

export function buffersEqual(a, b) {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i += 1) if (a[i] !== b[i]) return false;
  return true;
}

/** 统计缓冲中“深色墨色”像素数（用于确认撤销后原有笔迹确实回来） */
export function countDarkPixels(buf, width, height, luminanceThreshold = 110) {
  let n = 0;
  for (let p = 0; p < width * height; p += 1) {
    const i = p * 4;
    if (buf[i + 3] !== 255) continue;
    const lum = 0.299 * buf[i] + 0.587 * buf[i + 1] + 0.114 * buf[i + 2];
    if (lum < luminanceThreshold) n += 1;
  }
  return n;
}

// ---------------------------------------------------------------------------
// 命令式撤销历史（含旧分支截断语义）
// ---------------------------------------------------------------------------

export function validateStampInput(input) {
  if (!input || typeof input !== 'object') throw new TypeError('落印必须是对象');
  const s = {
    x: input.x,
    y: input.y,
    w: input.w,
    h: input.h,
    r: input.r ?? 255,
    g: input.g ?? 0,
    b: input.b ?? 0,
    a: input.a ?? 255,
  };
  // 支持 {color:'#RRGGBB'} 形式
  if (input.color != null && input.r == null) {
    const c = hexToRgba(input.color, input.a ?? 255);
    s.r = c.r; s.g = c.g; s.b = c.b; s.a = c.a;
  }
  for (const k of ['x', 'y', 'w', 'h']) {
    if (!Number.isInteger(s[k])) throw new TypeError(`矩形字段 ${k} 必须是整数，收到 ${String(s[k])}`);
  }
  if (s.w <= 0 || s.h <= 0) throw new RangeError(`矩形宽高必须为正：w=${s.w}, h=${s.h}`);
  for (const k of ['r', 'g', 'b', 'a']) {
    if (!Number.isInteger(s[k]) || s[k] < 0 || s[k] > 255) {
      throw new RangeError(`颜色通道 ${k} 必须是 0..255 的整数，收到 ${String(s[k])}`);
    }
  }
  if (s.x < -32768 || s.y < -32768 || s.x > 32767 || s.y > 32767) {
    throw new RangeError('矩形坐标超出存档 int16 范围');
  }
  if (s.w > 65535 || s.h > 65535) throw new RangeError('矩形尺寸超出存档 uint16 范围');
  return s;
}

/**
 * 签批文档：stamps 为当前生效的命令序列（也是撤销栈），redo 为被撤销的命令。
 * 关键语义：在撤销之后追加新落印会立即清空 redo —— 旧分支不可重现。
 */
export class SignoffHistory {
  constructor(width = CANVAS_WIDTH, height = CANVAS_HEIGHT, base = null) {
    this.width = width;
    this.height = height;
    this.base = base || createBaseLayer(width, height);
    this.stamps = [];
    this.redoStack = [];
  }

  get canUndo() { return this.stamps.length > 0; }
  get canRedo() { return this.redoStack.length > 0; }

  /** 追加一笔矩形落印；任何新分支都会截断 redo 栈。id 取当前序列位置（从 1 开始） */
  addStamp(input) {
    const stamp = validateStampInput(input);
    const command = { id: this.stamps.length + 1, ...stamp };
    this.stamps.push(command);
    this.redoStack.length = 0;
    return command;
  }

  /** 撤销末笔：弹出当前序列最后一条，放入 redo 栈；返回被撤销的命令 */
  undo() {
    const command = this.stamps.pop();
    if (!command) return null;
    this.redoStack.push(command);
    return command;
  }

  /** 重做一笔：从 redo 栈顶取回（与撤销顺序相反） */
  redo() {
    const command = this.redoStack.pop();
    if (!command) return null;
    this.stamps.push(command);
    return command;
  }

  /** 直接装载一组场景命令（用于演练/测试），清空双栈，id 按序列位置编号 */
  loadStamps(stamps) {
    this.stamps = stamps.map((s, i) => ({ id: i + 1, ...validateStampInput(s) }));
    this.redoStack.length = 0;
    return this;
  }

  reset() {
    this.stamps.length = 0;
    this.redoStack.length = 0;
    return this;
  }

  render() {
    return renderStamps(this.base, this.stamps, this.width, this.height);
  }

  /** 当前撤销历史的独立存档字节 */
  archiveBytes() {
    return encodeArchive({ width: this.width, height: this.height, stamps: this.stamps }).byteLength;
  }

  toArchive() {
    return encodeArchive({ width: this.width, height: this.height, stamps: this.stamps });
  }
}

// ---------------------------------------------------------------------------
// 紧凑二进制存档 RSG1（撤销历史的“独立存档”）
// ---------------------------------------------------------------------------

/**
 * 编码撤销历史为独立二进制存档：
 *   头部 11B：魔数 "RSG1"、版本 u8、画布宽 u16LE、高 u16LE、命令数 u16LE
 *   每笔 13B：类型 u8(=1 矩形)、x i16LE、y i16LE、w u16LE、h u16LE、r/g/b/a u8
 * 32 笔 ≈ 427 B；45 笔 ≈ 596 B，远低于 24 KiB。
 */
export function encodeArchive({ width, height, stamps }) {
  if (!Number.isInteger(width) || !Number.isInteger(height) || width <= 0 || height <= 0) {
    throw new TypeError('存档画布尺寸非法');
  }
  if (!Array.isArray(stamps)) throw new TypeError('stamps 必须是数组');
  if (stamps.length > 65535) throw new RangeError('命令数超出 uint16 范围');
  const bodyBytes = stamps.length * ARCHIVE_RECORD_BYTES;
  const bytes = new Uint8Array(ARCHIVE_HEADER_BYTES + bodyBytes);
  const dv = new DataView(bytes.buffer);
  bytes.set(ARCHIVE_MAGIC, 0);
  dv.setUint8(4, ARCHIVE_VERSION);
  dv.setUint16(5, width, true);
  dv.setUint16(7, height, true);
  dv.setUint16(9, stamps.length, true);
  let offset = ARCHIVE_HEADER_BYTES;
  for (const raw of stamps) {
    const s = validateStampInput(raw);
    dv.setUint8(offset, 1); // record type: rectangle
    offset += 1;
    dv.setInt16(offset, s.x, true); offset += 2;
    dv.setInt16(offset, s.y, true); offset += 2;
    dv.setUint16(offset, s.w, true); offset += 2;
    dv.setUint16(offset, s.h, true); offset += 2;
    dv.setUint8(offset, s.r); offset += 1;
    dv.setUint8(offset, s.g); offset += 1;
    dv.setUint8(offset, s.b); offset += 1;
    dv.setUint8(offset, s.a); offset += 1;
  }
  return bytes;
}

export class ArchiveFormatError extends Error {}

/** 解码 RSG1 存档；任何截断/魔数/版本/长度/取值异常都抛出 ArchiveFormatError */
export function decodeArchive(bytes) {
  if (!(bytes instanceof Uint8Array)) throw new ArchiveFormatError('存档必须是 Uint8Array');
  if (bytes.length < ARCHIVE_HEADER_BYTES) throw new ArchiveFormatError(`存档过短: ${bytes.length} < ${ARCHIVE_HEADER_BYTES}`);
  for (let i = 0; i < ARCHIVE_MAGIC.length; i += 1) {
    if (bytes[i] !== ARCHIVE_MAGIC[i]) throw new ArchiveFormatError('魔数不匹配，不是 RSG1 存档');
  }
  const dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const version = dv.getUint8(4);
  if (version !== ARCHIVE_VERSION) throw new ArchiveFormatError(`不支持的存档版本: ${version}`);
  const width = dv.getUint16(5, true);
  const height = dv.getUint16(7, true);
  const count = dv.getUint16(9, true);
  const expectedLength = ARCHIVE_HEADER_BYTES + count * ARCHIVE_RECORD_BYTES;
  if (bytes.length !== expectedLength) {
    throw new ArchiveFormatError(`存档长度 ${bytes.length} 与声明的 ${count} 条记录所需 ${expectedLength} 不一致（可能截断或损坏）`);
  }
  const stamps = [];
  let offset = ARCHIVE_HEADER_BYTES;
  for (let i = 0; i < count; i += 1) {
    const type = dv.getUint8(offset); offset += 1;
    if (type !== 1) throw new ArchiveFormatError(`第 ${i + 1} 条记录类型未知: ${type}`);
    const x = dv.getInt16(offset, true); offset += 2;
    const y = dv.getInt16(offset, true); offset += 2;
    const w = dv.getUint16(offset, true); offset += 2;
    const h = dv.getUint16(offset, true); offset += 2;
    const r = dv.getUint8(offset); offset += 1;
    const g = dv.getUint8(offset); offset += 1;
    const b = dv.getUint8(offset); offset += 1;
    const a = dv.getUint8(offset); offset += 1;
    if (w <= 0 || h <= 0) throw new ArchiveFormatError(`第 ${i + 1} 条矩形宽高非法: ${w}×${h}`);
    stamps.push({ x, y, w, h, r, g, b, a });
  }
  return { width, height, stamps };
}

/** 题面旧方案的全帧快照存档体积：每笔一张 W×H×4 位图 */
export function naiveSnapshotArchiveBytes(strokeCount, width = CANVAS_WIDTH, height = CANVAS_HEIGHT, channels = 4) {
  return strokeCount * width * height * channels;
}

// ---------------------------------------------------------------------------
// 合成场景（全部为固定输入，可复现）
// ---------------------------------------------------------------------------

/**
 * 题面主场景：连续叠画 32 笔不透明色块。
 * 前 31 笔由固定种子生成（互相重叠、全部位于 128×128 内），
 * 第 32 笔为固定矩形 LAST_STAMP_32，正压在主签名笔迹上且颜色唯一。
 */
export function makeThirtyTwoStamps() {
  const rnd = mulberry32(0xc0ffee32);
  const stamps = [];
  for (let i = 0; i < 31; i += 1) {
    const w = 18 + Math.floor(rnd() * 34); // 18..51
    const h = 12 + Math.floor(rnd() * 26); // 12..37
    const x = Math.floor(rnd() * (CANVAS_WIDTH - w));
    const y = Math.floor(rnd() * (CANVAS_HEIGHT - h));
    stamps.push(rectFromHex(x, y, w, h, PALETTE[i % PALETTE.length]));
  }
  stamps.push({ ...LAST_STAMP_32 });
  return stamps;
}

/**
 * 边界/压力场景：45 笔“部分重叠”矩形（确定性蛇形链式网格，合成输入）。
 * 7 列 × 7 行蛇形排布（取前 45 个槽位）：同行相邻锚点步进 17px，
 * 而矩形宽高为 26..35px，因此 44 对相邻笔必然相交；又因步进(17) + 对侧最小尺寸(26)
 * 大于任一笔最大尺寸(35)，相邻笔不可能互相包含 —— 即按构造保证“部分重叠”。
 * 边缘槽位会被裁剪/钳制在 128×128 内，钳制只向内移动，不破坏上述交叠关系。
 * 用途：验证 24 KiB 存档上限在 45 笔大量重叠时仍达标，以及逐笔撤销/重做核验。
 */
export function makeFortyFiveOverlapStamps(count = 45) {
  const COLS = 7;
  const stamps = [];
  for (let i = 0; i < count; i += 1) {
    const col = i % COLS;
    const row = Math.floor(i / COLS);
    const anchor = 4 + col * 17; // 同排相邻锚点间距 17
    const xAnchor = row % 2 === 0 ? anchor : 4 + (COLS - 1 - col) * 17; // 蛇形反向
    const yAnchor = 4 + row * 17;
    const w = 26 + ((i * 7) % 10); // 26..35 确定性变化
    const h = 26 + ((i * 3) % 10); // 26..35
    const x = Math.max(0, Math.min(CANVAS_WIDTH - w, xAnchor));
    const y = Math.max(0, Math.min(CANVAS_HEIGHT - h, yAnchor));
    stamps.push(rectFromHex(x, y, w, h, PALETTE[i % PALETTE.length]));
  }
  return stamps;
}

/** 常规小样例：4 笔阶梯式重叠色块（坐标手工可核） */
export function makeNormalSampleStamps() {
  return [
    rectFromHex(8, 8, 24, 16, '#D7263D'),
    rectFromHex(20, 16, 24, 16, '#2A9D8F'),
    rectFromHex(32, 24, 24, 16, '#457B9D'),
    rectFromHex(44, 32, 24, 16, '#F2C14E'),
  ];
}

/** 统计矩形两两交叠情况，作为“部分重叠”真实性的证据 */
export function overlapStats(stamps) {
  let intersectingPairs = 0;
  let partialPairs = 0; // 相交但互不包含
  let containedPairs = 0;
  for (let i = 0; i < stamps.length; i += 1) {
    for (let j = i + 1; j < stamps.length; j += 1) {
      const a = stamps[i];
      const b = stamps[j];
      const ix = Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x));
      const iy = Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));
      if (ix > 0 && iy > 0) {
        intersectingPairs += 1;
        const aContainsB = b.x >= a.x && b.y >= a.y && b.x + b.w <= a.x + a.w && b.y + b.h <= a.y + a.h;
        const bContainsA = a.x >= b.x && a.y >= b.y && a.x + a.w <= b.x + b.w && a.y + a.h <= b.y + b.h;
        if (aContainsB || bContainsA) containedPairs += 1;
        else partialPairs += 1;
      }
    }
  }
  return { pairs: stamps.length * (stamps.length - 1) / 2, intersectingPairs, partialPairs, containedPairs };
}

/** 简单计时（毫秒），用于性能核验 */
export function benchmark(label, fn, repeats = 20) {
  // 预热
  fn();
  const samples = [];
  for (let i = 0; i < repeats; i += 1) {
    const t0 = nowMs();
    fn();
    samples.push(nowMs() - t0);
  }
  const sorted = [...samples].sort((p, q) => p - q);
  const median = sorted[Math.floor(sorted.length / 2)];
  const best = sorted[0];
  return { label, repeats, medianMs: Number(median.toFixed(4)), bestMs: Number(best.toFixed(4)), samplesMs: samples.map((v) => Number(v.toFixed(4))) };
}
