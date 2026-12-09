// src/png-credit.js
// PNG Credit 公开稿最小化核心：浏览器与 Node 同构，无 DOM / 网络依赖。
//
// 契约（对应题面）：
//   1. 图像关键块（IHDR/PLTE/tRNS/IDAT/IEND 等非文字块）逐字节保留；
//   2. 文字块中只保留“文档顺序里最后一条生效的 Credit”，且整块字节原样保留；
//   3. 其余文字块（历史 Credit、Review 内部批注、未知文字块）全部删除；
//   4. 输出长度恒等于：不含文字块的同一原图长度 + 最后一条 Credit 块的序列化长度。

// 注意：不能 Object.freeze 类型化数组（V8 会抛 "Cannot freeze array buffer views"）；
// 该常量只读使用，导出普通 Uint8Array 即可。
export const PNG_SIGNATURE = new Uint8Array([
  0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a,
]);

export const TEXT_CHUNK_TYPES = new Set(['tEXt', 'zTXt', 'iTXt']);

export class PngFormatError extends Error {
  constructor(message, details) {
    super(message);
    this.name = 'PngFormatError';
    if (details !== undefined) this.details = details;
  }
}

/* ---------------- CRC-32（PNG 用 CRC-32/ISO-HDLC） ---------------- */

const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let n = 0; n < 256; n += 1) {
    let c = n;
    for (let k = 0; k < 8; k += 1) {
      c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1);
    }
    table[n] = c >>> 0;
  }
  return table;
})();

export function crc32(bytes, start = 0, end = bytes.length) {
  let crc = 0xffffffff;
  for (let i = start; i < end; i += 1) {
    crc = CRC_TABLE[(crc ^ bytes[i]) & 0xff] ^ (crc >>> 8);
  }
  return (crc ^ 0xffffffff) >>> 0;
}

/* ---------------- 基础工具 ---------------- */

export function toUint8Array(input) {
  if (input instanceof Uint8Array) return input;
  if (input instanceof ArrayBuffer) return new Uint8Array(input);
  if (ArrayBuffer.isView(input)) {
    return new Uint8Array(input.buffer, input.byteOffset, input.byteLength);
  }
  throw new PngFormatError('不支持的输入类型：需要 Uint8Array 或 ArrayBuffer');
}

function readU32BE(u8, offset) {
  return (
    ((u8[offset] << 24) >>> 0)
    | (u8[offset + 1] << 16)
    | (u8[offset + 2] << 8)
    | u8[offset + 3]
  ) >>> 0;
}

export function decodeLatin1(u8) {
  return new TextDecoder('iso-8859-1').decode(u8);
}

export function decodeUtf8(u8) {
  return new TextDecoder('utf-8').decode(u8);
}

function indexOfZero(u8, from) {
  for (let i = from; i < u8.length; i += 1) {
    if (u8[i] === 0) return i;
  }
  return -1;
}

/**
 * 关键字分类。题面中的署名关键字为 Credit，内部批注关键字为 Review。
 * 按 PNG 关键字约定做大小写与首尾空白的归一化（合成样例使用规范写法）。
 */
export function classifyKeyword(keyword) {
  const normalized = String(keyword || '').trim().toLowerCase();
  if (normalized === 'credit') return 'credit';
  if (normalized === 'review') return 'review';
  return 'other';
}

/* ---------------- 文字块结构解析（不做解压） ---------------- */

export function parseTextChunk(chunk) {
  const data = chunk.data;
  const nul = indexOfZero(data, 0);
  if (nul < 1) {
    throw new PngFormatError(`文字块 ${chunk.type} #${chunk.index} 缺少关键字结尾 NUL`, {
      chunkIndex: chunk.index,
    });
  }
  const keyword = decodeLatin1(data.subarray(0, nul));
  const info = {
    kind: chunk.type,
    index: chunk.index,
    keyword,
    classification: classifyKeyword(keyword),
    compressionFlag: 0,
    compressionMethod: 0,
    languageTag: '',
    translatedKeyword: '',
    text: null,
    compressed: false,
    // 压缩载荷的原始字节（zTXt 为 zlib 流；iTXt 在 compressionFlag=1 时为 zlib 流）
    compressionPayload: null,
    // 未压缩文本字节（iTXt 为 UTF-8；tEXt 直接给解码结果）
    textBytes: null,
  };

  if (chunk.type === 'tEXt') {
    info.textBytes = data.subarray(nul + 1);
    info.text = decodeLatin1(info.textBytes);
    return info;
  }

  if (chunk.type === 'zTXt') {
    if (nul + 2 > data.length) {
      throw new PngFormatError(`zTXt 块 #${chunk.index} 压缩方法字节缺失`);
    }
    info.compressionMethod = data[nul + 1];
    info.compressed = true;
    info.compressionPayload = data.subarray(nul + 2);
    return info;
  }

  // iTXt: keyword\0 compressionFlag compressionMethod languageTag\0 translatedKeyword\0 text
  let p = nul + 1;
  if (p >= data.length) throw new PngFormatError(`iTXt 块 #${chunk.index} 缺少压缩标志`);
  info.compressionFlag = data[p];
  p += 1;
  if (p >= data.length) throw new PngFormatError(`iTXt 块 #${chunk.index} 缺少压缩方法`);
  info.compressionMethod = data[p];
  p += 1;

  const langEnd = indexOfZero(data, p);
  if (langEnd < 0) throw new PngFormatError(`iTXt 块 #${chunk.index} 缺少语言标签结尾`);
  info.languageTag = decodeUtf8(data.subarray(p, langEnd));
  p = langEnd + 1;

  const translatedEnd = indexOfZero(data, p);
  if (translatedEnd < 0) throw new PngFormatError(`iTXt 块 #${chunk.index} 缺少译文关键字结尾`);
  info.translatedKeyword = decodeUtf8(data.subarray(p, translatedEnd));
  p = translatedEnd + 1;

  info.textBytes = data.subarray(p);
  info.compressed = info.compressionFlag === 1;
  if (info.compressed) {
    info.compressionPayload = info.textBytes;
  } else {
    info.text = decodeUtf8(info.textBytes);
  }
  return info;
}

/**
 * 读取文字块的可读文本。压缩块需要调用方提供 inflate（Node: zlib.inflateSync 包装；
 * 浏览器: DecompressionStream('deflate')）。无法解压时返回 null，不影响字节级重组。
 */
export async function readTextChunkText(chunk, inflate) {
  const info = chunk.textInfo;
  if (!info) return null;
  if (!info.compressed) return info.text;
  if (typeof inflate !== 'function') return null;
  const inflated = await inflate(info.compressionPayload);
  if (chunk.type === 'zTXt') return decodeLatin1(inflated);
  return decodeUtf8(inflated);
}

/* ---------------- PNG 块遍历 ---------------- */

export function parsePng(input) {
  const bytes = toUint8Array(input);
  if (bytes.length < PNG_SIGNATURE.length) {
    throw new PngFormatError('文件长度不足 8 字节，不是 PNG');
  }
  for (let i = 0; i < PNG_SIGNATURE.length; i += 1) {
    if (bytes[i] !== PNG_SIGNATURE[i]) {
      throw new PngFormatError('PNG 签名不匹配（文件可能已损坏或不是 PNG）');
    }
  }

  const chunks = [];
  const warnings = [];
  let ihdr = null;
  let offset = PNG_SIGNATURE.length;
  let index = 0;
  let reachedIend = false;

  while (offset + 8 <= bytes.length) {
    const dataLength = readU32BE(bytes, offset);
    const typeStart = offset + 4;
    const dataStart = offset + 8;
    const crcOffset = dataStart + dataLength;
    const end = crcOffset + 4;
    const type = String.fromCharCode(
      bytes[typeStart], bytes[typeStart + 1], bytes[typeStart + 2], bytes[typeStart + 3],
    );

    if (end > bytes.length) {
      throw new PngFormatError(
        `块 #${index}（${type}）声明数据长度 ${dataLength}，但文件在 ${bytes.length} 字节处截断`,
        { chunkIndex: index, type, dataLength, fileLength: bytes.length },
      );
    }

    const data = bytes.subarray(dataStart, crcOffset);
    const storedCrc = readU32BE(bytes, crcOffset);
    const calculatedCrc = crc32(bytes, typeStart, crcOffset);
    const crcValid = storedCrc === calculatedCrc;

    const chunk = {
      index,
      type,
      start: offset, // 长度字段起点
      dataLength, // 长度字段值（仅数据字节数）
      dataOffset: dataStart,
      data,
      crcOffset,
      end, // 整块结束偏移（不含）
      serializedLength: end - offset, // 整块序列化字节数 = 12 + dataLength
      crc: storedCrc,
      crcValid,
      isText: TEXT_CHUNK_TYPES.has(type),
      textInfo: null,
      textParseError: null,
    };

    if (!crcValid) {
      warnings.push(`块 #${index} ${type} 的 CRC 不匹配（存储 0x${storedCrc.toString(16)} / 计算 0x${calculatedCrc.toString(16)}）`);
    }

    if (chunk.isText) {
      try {
        chunk.textInfo = parseTextChunk(chunk);
      } catch (err) {
        chunk.textParseError = err.message;
        warnings.push(err.message);
      }
    }

    if (type === 'IHDR' && dataLength >= 13) {
      ihdr = {
        width: readU32BE(data, 0),
        height: readU32BE(data, 4),
        bitDepth: data[8],
        colorType: data[9],
        compression: data[10],
        filter: data[11],
        interlace: data[12],
      };
    }

    chunks.push(chunk);
    offset = end;
    index += 1;
    if (type === 'IEND') {
      reachedIend = true;
      break;
    }
  }

  if (!reachedIend) {
    throw new PngFormatError('未找到 IEND 块，PNG 结构不完整');
  }

  return {
    bytes,
    chunks,
    ihdr,
    trailingBytes: bytes.subarray(offset), // IEND 之后的尾随字节（原样保留）
    warnings,
  };
}

/* ---------------- 字节查找（数据最小化泄漏核验） ---------------- */

export function includesBytes(haystack, needle) {
  if (!needle || needle.length === 0) return true;
  if (needle.length > haystack.length) return false;
  const last = haystack.length - needle.length;
  outer: for (let i = 0; i <= last; i += 1) {
    for (let j = 0; j < needle.length; j += 1) {
      if (haystack[i + j] !== needle[j]) continue outer;
    }
    return true;
  }
  return false;
}

export function findLeakedNeedles(outputBytes, needles) {
  const leaks = [];
  for (const needle of needles) {
    const bytes = typeof needle === 'string' ? new TextEncoder().encode(needle) : needle;
    if (bytes.length > 0 && includesBytes(outputBytes, bytes)) leaks.push(needle);
  }
  return leaks;
}

/* ---------------- 核心：规划并生成公开稿 ---------------- */

/**
 * 计算最小化方案（不直接产出也可用于 UI 展示）。
 * 返回 output 为重组后的公开稿字节；选择规则：文档顺序中最后一条
 * 分类为 credit 且可解析的文字块。
 */
export function planPublicPng(input) {
  const parsed = parsePng(input);
  const { chunks, trailingBytes } = parsed;

  const creditChunks = chunks.filter((c) => c.isText && c.textInfo?.classification === 'credit');
  const reviewChunks = chunks.filter((c) => c.textInfo?.classification === 'review');
  const lastCredit = creditChunks.length > 0 ? creditChunks[creditChunks.length - 1] : null;

  const retainedTextIndexes = new Set(lastCredit ? [lastCredit.index] : []);
  const keptChunks = [];
  const removedChunks = [];

  for (const chunk of chunks) {
    if (chunk.isText && !retainedTextIndexes.has(chunk.index)) {
      removedChunks.push(chunk);
    } else {
      keptChunks.push(chunk);
    }
  }

  // 防御性校验：凡是会进入公开稿的块，CRC 必须正确；
  // 被整体删除的历史/批注块即使 CRC 损坏也不影响公开稿。
  const badKept = keptChunks.filter((c) => !c.crcValid);
  if (badKept.length > 0) {
    throw new PngFormatError(
      `保留块存在 CRC 错误，拒绝生成公开稿：${badKept.map((c) => `#${c.index} ${c.type}`).join(', ')}`,
      { badKeptIndexes: badKept.map((c) => c.index) },
    );
  }
  if (lastCredit && lastCredit.textParseError) {
    throw new PngFormatError(`最后一条 Credit 块无法解析：${lastCredit.textParseError}`);
  }

  const signatureLength = PNG_SIGNATURE.length;
  const keptChunkBytes = keptChunks.reduce((sum, c) => sum + c.serializedLength, 0);
  const outputLength = signatureLength + keptChunkBytes + trailingBytes.length;
  const output = new Uint8Array(outputLength);
  output.set(PNG_SIGNATURE, 0);

  let cursor = signatureLength;
  for (const chunk of keptChunks) {
    output.set(parsed.bytes.subarray(chunk.start, chunk.end), cursor);
    cursor += chunk.serializedLength;
  }
  output.set(trailingBytes, cursor);

  // “不含文字块的同一原图”的长度：签名 + 全部非文字块 + 尾随字节。
  const baseLength = signatureLength
    + chunks.filter((c) => !c.isText).reduce((sum, c) => sum + c.serializedLength, 0)
    + trailingBytes.length;
  const lastCreditLength = lastCredit ? lastCredit.serializedLength : 0;
  const expectedPublicLength = baseLength + lastCreditLength;

  const stats = {
    originalLength: parsed.bytes.length,
    baseLength,
    lastCreditLength,
    expectedPublicLength,
    publicLength: output.length,
    sizeFormulaHolds: output.length === expectedPublicLength,
    removedBytes: removedChunks.reduce((sum, c) => sum + c.serializedLength, 0),
    creditRevisionCount: creditChunks.length,
    reviewChunkCount: reviewChunks.length,
    removedTextChunkCount: removedChunks.length,
    keptChunkCount: keptChunks.length,
  };

  return {
    output,
    parsed,
    lastCredit,
    creditChunks,
    reviewChunks,
    keptChunks,
    removedChunks,
    stats,
    warnings: parsed.warnings,
  };
}

/** 便捷入口：返回公开稿 Uint8Array。 */
export function minimizePng(input) {
  return planPublicPng(input).output;
}

/** 供 UI / 测试使用的整块摘要。 */
export function summarizeChunk(chunk) {
  return {
    index: chunk.index,
    type: chunk.type,
    dataLength: chunk.dataLength,
    serializedLength: chunk.serializedLength,
    start: chunk.start,
    end: chunk.end,
    crcValid: chunk.crcValid,
    isText: chunk.isText,
    classification: chunk.textInfo?.classification ?? null,
    keyword: chunk.textInfo?.keyword ?? null,
    textPreview: chunk.textInfo?.text
      ?? (chunk.textInfo?.compressed ? '（压缩文字，需解压显示）' : null),
  };
}
