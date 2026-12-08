// 最小但真实的 Source Map v3 消费者：
// 解析 mappings（VLQ + 分号/逗号分段 + 跨段增量状态），
// 支持按生成位置二分查找“最近的前导段”，返回 1-based 原始行列。
// 仅实现本题所需子集；对损坏输入抛 SourceMapFormatError，由上层做防御性降级。

import { decodeVlq } from './vlq.js';

export class SourceMapFormatError extends Error {
  constructor(message, cause) {
    super(message);
    this.name = 'SourceMapFormatError';
    if (cause) this.cause = cause;
  }
}

/**
 * 解析 mappings 字符串为按生成行（0-based）组织的段数组。
 * 每个段：{ genCol, sourceIndex?, origLine?, origCol?, nameIndex? }，坐标均为 0-based 绝对值。
 */
export function parseMappings(mappings) {
  if (typeof mappings !== 'string') {
    throw new SourceMapFormatError('mappings 必须是字符串');
  }
  const lines = mappings.split(';');
  const parsedLines = [];

  // 跨生成行保持的增量累计状态（与 Source Map v3 规范一致）
  let sourceIndex = 0;
  let originalLine = 0;
  let originalColumn = 0;
  let nameIndex = 0;

  for (let lineIndex = 0; lineIndex < lines.length; lineIndex += 1) {
    const lineText = lines[lineIndex];
    if (lineText.length === 0) {
      parsedLines.push([]);
      continue;
    }

    let generatedColumn = 0; // 生成列增量每行重置为 0
    const segments = [];
    const segmentTexts = lineText.split(',');

    for (const segmentText of segmentTexts) {
      if (segmentText.length === 0) {
        throw new SourceMapFormatError(`第 ${lineIndex + 1} 生成行存在空映射段`);
      }
      const fields = [];
      let pos = 0;
      while (pos < segmentText.length) {
        let decoded;
        try {
          decoded = decodeVlq(segmentText, pos);
        } catch (err) {
          throw new SourceMapFormatError(`映射段 ${JSON.stringify(segmentText)} 的 VLQ 解码失败：${err.message}`, err);
        }
        fields.push(decoded.value);
        pos = decoded.pos;
      }

      // 规范允许的段字段数：1（仅生成列）、4（+源/原行/原列）、5（+名称）
      if (fields.length !== 1 && fields.length !== 4 && fields.length !== 5) {
        throw new SourceMapFormatError(
          `映射段 ${JSON.stringify(segmentText)} 含 ${fields.length} 个 VLQ 字段，仅允许 1/4/5 个`,
        );
      }

      generatedColumn += fields[0];
      const segment = { genCol: generatedColumn };

      let field = 1;
      if (fields.length >= 4) {
        sourceIndex += fields[field];
        field += 1;
        originalLine += fields[field];
        field += 1;
        originalColumn += fields[field];
        field += 1;

        if (sourceIndex < 0) throw new SourceMapFormatError('source 索引累计为负，地图损坏');
        segment.sourceIndex = sourceIndex;
        segment.origLine = originalLine;
        segment.origCol = originalColumn;
      }
      if (fields.length === 5) {
        nameIndex += fields[field];
        if (nameIndex < 0) throw new SourceMapFormatError('name 索引累计为负，地图损坏');
        segment.nameIndex = nameIndex;
      }

      segments.push(segment);
    }

    // 生成列必须单调不减；排序可容忍生成器的轻微乱序并保证二分查找正确
    segments.sort((a, b) => a.genCol - b.genCol);
    parsedLines.push(segments);
  }

  return parsedLines;
}

function validatePosition(line, column) {
  if (!Number.isInteger(line) || !Number.isInteger(column)) {
    throw new TypeError(`定位坐标必须是整数，收到 line=${String(line)} column=${String(column)}`);
  }
  if (line < 1 || column < 1) {
    throw new RangeError(`定位坐标必须为 1-based 正整数，收到 line=${line} column=${column}`);
  }
}

/**
 * 创建 Source Map 消费者。
 * @param {object|string} mapInput 已解析的 map 对象或 JSON 字符串
 * @returns {SourceMapConsumer}
 */
export function createSourceMapConsumer(mapInput) {
  let map = mapInput;
  if (typeof mapInput === 'string') {
    try {
      map = JSON.parse(mapInput);
    } catch (err) {
      throw new SourceMapFormatError('Source Map JSON 解析失败', err);
    }
  }
  if (!map || typeof map !== 'object') {
    throw new SourceMapFormatError('Source Map 不是对象');
  }
  if (map.version !== 3) {
    throw new SourceMapFormatError(`仅支持 Source Map v3，收到 version=${String(map.version)}`);
  }
  if (!Array.isArray(map.sources)) {
    throw new SourceMapFormatError('Source Map 缺少 sources 数组');
  }
  if (map.names !== undefined && !Array.isArray(map.names)) {
    throw new SourceMapFormatError('Source Map 的 names 字段必须是数组');
  }

  const lines = parseMappings(map.mappings);
  const totalSegments = lines.reduce((sum, segs) => sum + segs.length, 0);

  /**
   * 将 1-based 生成位置解析为 1-based 原始位置。
   * 规则：在目标生成行上取 genCol <= 目标列(0-based) 的最后一个段；
   * 若目标列早于首个段，或该行无映射，则返回 null（调用方按“无映射”降级）。
   */
  function resolve({ line, column }) {
    validatePosition(line, column);
    const targetGenCol0 = column - 1;
    const segments = lines[line - 1];
    if (!segments || segments.length === 0) return null;

    let low = 0;
    let high = segments.length - 1;
    let answer = -1;
    while (low <= high) {
      const mid = (low + high) >> 1;
      if (segments[mid].genCol <= targetGenCol0) {
        answer = mid;
        low = mid + 1;
      } else {
        high = mid - 1;
      }
    }
    if (answer === -1) return null;

    const segment = segments[answer];
    if (segment.sourceIndex === undefined) return null; // 仅推进生成列的段

    const source = map.sources[segment.sourceIndex];
    if (source === undefined) {
      throw new SourceMapFormatError(
        `映射段引用了不存在的 sources[${segment.sourceIndex}]`,
      );
    }

    let name = null;
    if (segment.nameIndex !== undefined) {
      name = map.names?.[segment.nameIndex] ?? null;
    }

    return {
      source,
      sourceIndex: segment.sourceIndex,
      line: segment.origLine + 1, // 内部 0-based → 对外 1-based
      column: segment.origCol + 1,
      name,
    };
  }

  /** 取原始源码行文本（来自随图合成的 sourcesContent），用于卡片上下文展示。 */
  function sourceLine(source, line1, context = 0) {
    const idx = map.sources.indexOf(source);
    if (idx === -1 || !Array.isArray(map.sourcesContent)) return null;
    const content = map.sourcesContent[idx];
    if (typeof content !== 'string') return null;
    const allLines = content.split('\n');
    const start = Math.max(0, line1 - 1 - context);
    const end = Math.min(allLines.length, line1 + context);
    return allLines.slice(start, end).map((text, i) => ({
      line: start + i + 1,
      text,
      isTarget: start + i + 1 === line1,
    }));
  }

  return {
    kind: 'SourceMapConsumer',
    version: 3,
    file: map.file ?? null,
    sources: [...map.sources],
    names: Array.isArray(map.names) ? [...map.names] : [],
    hasSourcesContent: Array.isArray(map.sourcesContent),
    generatedLineCount: lines.length,
    segmentCount: totalSegments,
    resolve,
    originalPositionFor: resolve,
    sourceLine,
  };
}
