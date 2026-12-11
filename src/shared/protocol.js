// 稿笺查看器 · 双格式阅读包协议核心
// 纯合成输入，同构 ESM：浏览器与 Node 测试共用同一份实现，不依赖任何 DOM / 网络 API。
//
// 题面字节约定（公开输入样例）：
//   两种稿件前两个字节相同：0x50 0x51（ASCII "PQ"）
//   第三字节 0x41（'A'）= A 格式；0x42（'B'）= B 格式
//   前缀不足 3 字节时不得给出任何猜测结果。

export const MAGIC_BYTES = [0x50, 0x51];
export const KIND_A = 0x41; // 'A'
export const KIND_B = 0x42; // 'B'
export const PREFIX_LENGTH = 3;

// 两套独立“格式阅读包”的精确体积预算（字节）。
// A 包必须恰好 7 KiB；混读 A+B 正文累计至多 16 KiB。
export const PACKAGE_BYTES = Object.freeze({ A: 7168, B: 9216 });
export const MIXED_BUDGET_BYTES = 16384; // 16 KiB，A+B 取到边界值

// 阅读包容器魔数 "RPKG"
export const PKG_MAGIC = new Uint8Array([0x52, 0x50, 0x4b, 0x47]);
export const PKG_VERSION = 1;

export function kindByteToKind(byte) {
  if (byte === KIND_A) return 'A';
  if (byte === KIND_B) return 'B';
  return null;
}

export function kindToKindByte(kind) {
  return kind === 'A' ? KIND_A : KIND_B;
}

export function concatBytes(parts) {
  const list = parts.filter((p) => p != null && p.length > 0);
  const total = list.reduce((sum, p) => sum + p.length, 0);
  const out = new Uint8Array(total);
  let offset = 0;
  for (const part of list) {
    out.set(part, offset);
    offset += part.length;
  }
  return out;
}

function u16be(value) {
  return new Uint8Array([(value >> 8) & 0xff, value & 0xff]);
}

// ---------------------------------------------------------------------------
// 合成稿件语料（全部为本机生成的虚构稿笺，不含任何真实数据）
// ---------------------------------------------------------------------------

export const DOCS = [
  {
    id: 'a-alpha',
    kind: 'A',
    title: 'A 稿《晨风笺》',
    framing: 'newline-text', // A 包声明：UTF-8 换行文本
    lines: [
      '[A-ALPHA·01] 晨风吹过稿笺角，第一行字先亮了起来。',
      '[A-ALPHA·02] 两页前缀都是 50 51，第三字节才写下 A。',
      '[A-ALPHA·03] 完整正文分成许多块抵达，解析器逐块续接。',
      '[A-ALPHA·04] 读 A 只取 A 阅读包 7168 字节，不等 B 包。',
      '[A-ALPHA·05] 快速切到别的页签，本窗的字仍只属于本页。',
      '[A-ALPHA·06] 末行：localhost 上的合成 A 稿，核验完毕。',
    ],
  },
  {
    id: 'a-beta',
    kind: 'A',
    title: 'A 稿《夜雨笺》',
    framing: 'newline-text',
    lines: [
      '[A-BETA·01] 夜雨落在窗台上，第二张 A 稿在新页签摊开。',
      '[A-BETA·02] 同样的 50 51 开头，同样的第三字节 41。',
      '[A-BETA·03] 两张 A 稿共用同一份 A 阅读包响应。',
      '[A-BETA·04] 前缀未满三字节时，稿笺纸面保持空白。',
      '[A-BETA·05] 第三字节未到的页签，不能先显示猜测结果。',
      '[A-BETA·06] 末行：两张冷开 A 稿各自首行可见。',
    ],
  },
  {
    id: 'b-gamma',
    kind: 'B',
    title: 'B 稿《密格笺》',
    framing: 'length-records', // B 包声明：[u16 长度][UTF-8 行] 记录流
    lines: [
      '[B-GAMMA·01] 密格稿第一行：第三字节是 42，而不是 41。',
      '[B-GAMMA·02] B 阅读包按长度前缀记录逐行解出正文。',
      '[B-GAMMA·03] A、B 两包正文合计至多 16384 字节。',
      '[B-GAMMA·04] 快速切签时，B 的第一行不得放进 A 窗。',
      '[B-GAMMA·05] 每个页签持有独立缓冲、解析状态与渲染目标。',
      '[B-GAMMA·06] 末行：混读累计 16384，正好压在预算边界。',
    ],
  },
  {
    id: 'b-delta',
    kind: 'B',
    title: 'B 稿《星窗笺》',
    framing: 'length-records',
    lines: [
      '[B-DELTA·01] 星窗下的 B 稿首行，机器标记 B-DELTA。',
      '[B-DELTA·02] 长度前缀记录允许横跨任意数据块边界。',
      '[B-DELTA·03] 即使逐字节喂入，也能完整重组每一行。',
      '[B-DELTA·04] 末行：任意切分边界测试通过。',
    ],
  },
];

// 边界 / 反例语料：未知第三字节、错误魔数、前缀不足场景。
export const EDGE_DOCS = [
  {
    id: 'edge-bad-kind',
    kindByte: 0x43, // 'C'：既不是 A 也不是 B
    title: '边界·未知第三字节 C',
    framing: 'newline-text',
    lines: ['[EDGE-BAD-KIND] 这一行在合法流程中永远不应上纸。'],
  },
  {
    id: 'edge-bad-magic',
    magic: [0x58, 0x51], // 'XQ'：魔数错误
    kindByte: KIND_A,
    title: '边界·错误前缀魔数',
    framing: 'newline-text',
    lines: ['[EDGE-BAD-MAGIC] 魔数错误时不应渲染。'],
  },
  {
    id: 'edge-short',
    kind: 'A',
    title: '边界·前缀分块延迟',
    framing: 'newline-text',
    lines: ['[EDGE-SHORT·01] 前缀逐块到齐后，本行才允许可见。'],
  },
];

export function getDoc(id) {
  return DOCS.find((d) => d.id === id) || EDGE_DOCS.find((d) => d.id === id) || null;
}

// ---------------------------------------------------------------------------
// 稿件二进制编码
// ---------------------------------------------------------------------------

export function encodeBody(doc) {
  if (doc.framing === 'length-records') {
    return concatBytes(
      doc.lines.map((line) => {
        const text = new TextEncoder().encode(line);
        if (text.length > 0xffff) throw new Error(`记录过长: ${doc.id}`);
        return concatBytes([u16be(text.length), text]);
      }),
    );
  }
  // newline-text：统一以 LF 分行并带结尾换行，便于增量解码器交出全部行。
  return new TextEncoder().encode(doc.lines.join('\n') + '\n');
}

export function encodeManuscript(doc) {
  const magic = doc.magic || MAGIC_BYTES;
  const kindByte = doc.kindByte ?? kindToKindByte(doc.kind);
  return concatBytes([new Uint8Array([magic[0], magic[1], kindByte]), encodeBody(doc)]);
}

// ---------------------------------------------------------------------------
// 格式阅读包（二进制容器：头 + JSON 清单 + 规则载荷 + 定长填充）
// 体积由 PACKAGE_BYTES 精确固定，网络面板 / CDP / 服务端日志三方均可核对。
// ---------------------------------------------------------------------------

function themeFor(kind) {
  if (kind === 'A') {
    return {
      paper: '#fbf6ea',
      paperEdge: '#e9dcbc',
      ink: '#2e2a23',
      muted: '#8a7a5c',
      accent: '#9a6b2f',
      rule: '#e7d9b8',
      tab: '#f2e6cb',
      tabActive: '#fbf6ea',
    };
  }
  return {
    paper: '#f2f8fc',
    paperEdge: '#d3e4f1',
    ink: '#20303f',
    muted: '#5d788e',
    accent: '#2f6f96',
    rule: '#cbe1f0',
    tab: '#d9ebf6',
    tabActive: '#f2f8fc',
  };
}

export function buildPackage(kind, totalBytes = PACKAGE_BYTES[kind]) {
  if (kind !== 'A' && kind !== 'B') throw new Error(`未知格式包: ${kind}`);
  const kindByte = kindToKindByte(kind);
  const manifest = {
    package: 'gaojian-format-reader',
    schema: 'gaojian-rpkg/1',
    version: PKG_VERSION,
    format: kind,
    kindByte,
    framing: kind === 'A' ? 'newline-text' : 'length-records',
    newlineByte: 0x0a,
    recordLengthBytes: kind === 'B' ? 2 : 0,
    theme: themeFor(kind),
    typography: { fontSizePx: 17, lineHeight: 1.95, maxWidthPx: 760 },
    synthetic: true,
  };
  const rulesPayload = {
    rules: [
      { id: 'keep-own-buffer', description: '每个页签独立缓冲，禁止共享解析状态' },
      { id: 'prefix-first', description: '第三字节到齐前纸面必须为空' },
      { id: 'lazy-package', description: '仅在格式确认后加载对应阅读包' },
      { id: 'own-render-target', description: '解码行只写入本页签自己的纸面' },
    ],
    markers: kind === 'A' ? ['A-ALPHA', 'A-BETA'] : ['B-GAMMA', 'B-DELTA'],
  };
  const manifestBytes = new TextEncoder().encode(JSON.stringify(manifest));
  const payloadJson = new TextEncoder().encode(JSON.stringify(rulesPayload));
  const payloadSection = concatBytes([u16be(payloadJson.length), payloadJson]);

  const header = concatBytes([
    PKG_MAGIC,
    new Uint8Array([PKG_VERSION, kindByte]),
    u16be(manifestBytes.length),
  ]);
  const used = header.length + manifestBytes.length + payloadSection.length;
  if (used > totalBytes) {
    throw new Error(`包内容 ${used} 超过目标体积 ${totalBytes}`);
  }
  const out = new Uint8Array(totalBytes); // 剩余为确定性 0x00 填充
  out.set(header, 0);
  out.set(manifestBytes, header.length);
  out.set(payloadSection, header.length + manifestBytes.length);
  return out;
}

export function parsePackage(bytes, expectedKind = null) {
  if (!(bytes instanceof Uint8Array) || bytes.length < 8) {
    throw new Error('阅读包长度不足');
  }
  for (let i = 0; i < PKG_MAGIC.length; i++) {
    if (bytes[i] !== PKG_MAGIC[i]) throw new Error('阅读包魔数错误（非 RPKG）');
  }
  const version = bytes[4];
  const kindByte = bytes[5];
  if (version !== PKG_VERSION) throw new Error(`阅读包版本不支持: ${version}`);
  const kind = kindByteToKind(kindByte);
  if (!kind) throw new Error(`阅读包格式字节未知: 0x${kindByte.toString(16)}`);
  if (expectedKind && kind !== expectedKind) {
    throw new Error(`阅读包格式不匹配: 期望 ${expectedKind}，实际 ${kind}`);
  }
  const manifestLen = (bytes[6] << 8) | bytes[7];
  const manifestStart = 8;
  const manifestEnd = manifestStart + manifestLen;
  if (manifestEnd + 2 > bytes.length) throw new Error('阅读包清单越界');
  const manifest = JSON.parse(new TextDecoder().decode(bytes.subarray(manifestStart, manifestEnd)));
  const payloadLen = (bytes[manifestEnd] << 8) | bytes[manifestEnd + 1];
  const payloadStart = manifestEnd + 2;
  const payloadEnd = payloadStart + payloadLen;
  if (payloadEnd > bytes.length) throw new Error('阅读包规则载荷越界');
  const payload = JSON.parse(new TextDecoder().decode(bytes.subarray(payloadStart, payloadEnd)));
  return { kind, kindByte, version, manifest, payload, byteLength: bytes.length };
}

// ---------------------------------------------------------------------------
// 增量行解码器（由阅读包清单选择，跨任意数据块边界工作）
// ---------------------------------------------------------------------------

export class NewlineTextDecoder {
  constructor() {
    this.textDecoder = new TextDecoder('utf-8');
    this.tail = '';
  }

  push(chunk) {
    const text = this.textDecoder.decode(chunk, { stream: true });
    const joined = this.tail + text;
    const parts = joined.split('\n');
    this.tail = parts.pop(); // 最后一段可能是不完整行
    return parts.filter((line) => line.length > 0);
  }

  flush() {
    const rest = this.tail;
    this.tail = '';
    return rest.length > 0 ? [rest] : [];
  }
}

export class LengthRecordDecoder {
  constructor(recordLengthBytes = 2) {
    if (recordLengthBytes !== 2) throw new Error('当前合成 B 包仅支持 u16 记录长度');
    this.buffer = new Uint8Array(0);
  }

  push(chunk) {
    this.buffer = concatBytes([this.buffer, chunk]);
    const lines = [];
    let offset = 0;
    while (this.buffer.length - offset >= 2) {
      const length = (this.buffer[offset] << 8) | this.buffer[offset + 1];
      const recordStart = offset + 2;
      const recordEnd = recordStart + length;
      if (this.buffer.length < recordEnd) break; // 记录未到齐，继续等待
      const record = this.buffer.subarray(recordStart, recordEnd);
      lines.push(new TextDecoder('utf-8').decode(record));
      offset = recordEnd;
    }
    this.buffer = this.buffer.slice(offset);
    return lines;
  }

  flush() {
    // 合法语料以完整记录结尾；残留半条记录不猜测、不输出。
    return [];
  }
}

export function createLineDecoder(pkg) {
  const framing = pkg?.manifest?.framing;
  if (framing === 'newline-text') return new NewlineTextDecoder();
  if (framing === 'length-records') {
    return new LengthRecordDecoder(pkg.manifest.recordLengthBytes || 2);
  }
  throw new Error(`阅读包声明了未知正文分帧: ${String(framing)}`);
}

// ---------------------------------------------------------------------------
// 分块节拍规划：服务端 / 浏览器本地节拍源 / 测试共用同一套切分语义
//
// preset:
//   prefix2  第一块 2 字节（仅 50 51），停顿 hold；第二块 1 字节（第三字节），
//            停顿 step；其余按 chunk 字节切块，块间 step。
//   prefix1  第一块 1 字节（只有 50），停顿 hold；第二块 2 字节（51 + 第三字节）。
//   instant  一次性整块到达。
// 也可用 cuts="2,1,64,..." 显式指定每块字节数，rest 表示剩余全部。
// ---------------------------------------------------------------------------

export function planChunkSizes(total, options = {}) {
  const preset = options.preset || 'prefix2';
  let cuts;
  if (options.cuts != null) {
    cuts = String(options.cuts)
      .split(',')
      .map((token) => (token.trim() === 'rest' ? Number.POSITIVE_INFINITY : Number.parseInt(token, 10)));
  } else if (preset === 'instant') {
    cuts = [Number.POSITIVE_INFINITY];
  } else if (preset === 'prefix1') {
    cuts = [1, 2];
  } else {
    cuts = [2, 1]; // prefix2
  }
  const chunkSize = Number(options.chunk ?? 48);
  const sizes = [];
  let offset = 0;
  for (const cut of cuts) {
    if (offset >= total) break;
    const size = Number.isFinite(cut) ? Math.min(cut, total - offset) : total - offset;
    if (size > 0) sizes.push(size);
    offset += size;
  }
  while (offset < total) {
    const size = Math.min(chunkSize > 0 ? chunkSize : 48, total - offset);
    sizes.push(size);
    offset += size;
  }
  return sizes;
}

export function planChunkDelays(sizes, options = {}) {
  const hold = Number(options.hold ?? 500);
  const step = Number(options.step ?? 70);
  return sizes.map((_, index) => {
    if (index === 0) return 0;
    if (index === 1) return hold; // 前缀首块与第三字节之间的“未知期”
    return step;
  });
}

export function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

// 浏览器 / Node 18+ 均可使用的本地节拍字节流（纯静态托管时也能复现多块到达）。
export function createPacedByteStream(bytes, options = {}) {
  const data = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  const sizes = planChunkSizes(data.length, options);
  const delays = planChunkDelays(sizes, options);
  return new ReadableStream({
    async start(controller) {
      let offset = 0;
      try {
        for (let i = 0; i < sizes.length; i += 1) {
          if (delays[i] > 0) await sleep(delays[i]);
          const size = sizes[i];
          controller.enqueue(data.subarray(offset, offset + size).slice());
          offset += size;
        }
        controller.close();
      } catch (err) {
        controller.error(err);
      }
    },
  });
}
