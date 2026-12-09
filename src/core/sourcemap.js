// Source Map v3 解析与“无原稿区间”识别。
//
// 题面语义：发布代码只有一行，其中业务语句来自甲(jia.js)、乙(yi.js)两个
// 128 字节原稿单元，中间夹着自动包装段。SourceMap 用“只有生成列一个字段”
// 的 segment（Source Map v3 规范允许的 1 字段 segment）显式标记无原稿区间：
// 该 segment 起点到下一个 segment 起点之间的生成列，不对应任何原稿。
//
// 为防御不同工具链的写法，解析器同时承认显式哨兵来源（见 NO_ORIGIN_SOURCES）。

import { decodeVlq } from './vlq.js';

/**
 * 显式“无原稿”哨兵来源名。标准映射里不会出现这些名字；
 * 若合成/内部 map 用它们标记包装段，解析器同样按无原稿处理。
 */
export const NO_ORIGIN_SOURCES = Object.freeze([
  null,
  'null',
  '__no_original__',
  'no-original',
  'no-source',
  'wrapper://no-original',
]);

const NO_ORIGIN_PREFIXES = ['no-original:', 'no-source:', 'wrapper://'];

/**
 * 判断某个 sources 数组项是否是显式无原稿标记。
 * @param {unknown} source
 * @returns {boolean}
 */
export function isNoOriginSource(source) {
  if (source === null || source === undefined) return true;
  if (typeof source !== 'string') return false;
  if (NO_ORIGIN_SOURCES.includes(source)) return true;
  return NO_ORIGIN_PREFIXES.some((prefix) => source.startsWith(prefix));
}

/**
 * 解析 mappings 字符串为带绝对坐标的 segment 列表。
 *
 * 每个 segment 字段数为 1（仅生成列）→ 显式无原稿；
 * 字段数为 4 或 5 → 带 source/originalLine/originalColumn（可选 name）。
 *
 * @param {string} mappings
 * @returns {Array<{
 *   generatedLine:number, generatedColumn:number,
 *   originKind:'no-original'|'original',
 *   sourceIndex:number|null, source:string|null,
 *   sourceLine:number|null, sourceColumn:number|null,
 *   nameIndex:number|null, reason:string
 * }>}
 */
export function parseMappings(mappings) {
  if (typeof mappings !== 'string') {
    throw new TypeError('SourceMap: mappings 必须是字符串');
  }

  /** @type {ReturnType<parseMappings>} */
  const segments = [];

  // 相对状态：生成列每行重置；source/原行/原列/name 跨 segment 持续。
  let generatedColumn = 0;
  let sourceIndex = 0;
  let originalLineZeroBased = 0;
  let originalColumn = 0;
  let nameIndex = 0;

  const generatedLines = mappings.split(';');
  generatedLines.forEach((lineText, lineOffset) => {
    const generatedLine = lineOffset + 1;
    generatedColumn = 0;

    if (lineText.length === 0) return;

    for (const segmentText of lineText.split(',')) {
      if (segmentText.length === 0) continue;
      const fields = decodeVlq(segmentText);

      generatedColumn += fields[0];

      if (fields.length === 1) {
        // 规范的 1 字段 segment：该生成位置显式没有对应原稿。
        segments.push({
          generatedLine,
          generatedColumn,
          originKind: 'no-original',
          reason: 'one-field-segment',
          sourceIndex: null,
          source: null,
          sourceLine: null,
          sourceColumn: null,
          nameIndex: null,
        });
        continue;
      }

      if (fields.length !== 4 && fields.length !== 5) {
        throw new Error(
          `SourceMap: segment 字段数必须为 1/4/5，实际为 ${fields.length}（${segmentText}）`,
        );
      }

      sourceIndex += fields[1];
      originalLineZeroBased += fields[2];
      originalColumn += fields[3];
      if (fields.length === 5) {
        nameIndex += fields[4];
      }

      segments.push({
        generatedLine,
        generatedColumn,
        originKind: 'original', // 先占位，parseSourceMap 再按 sources 修正哨兵
        reason: 'mapped',
        sourceIndex,
        source: null,
        sourceLine: originalLineZeroBased + 1, // 对外统一 1 基行号
        sourceColumn: originalColumn, // 原稿列保持 0 基（Source Map 约定）
        nameIndex: fields.length === 5 ? nameIndex : null,
      });
    }
  });

  return segments;
}

/**
 * 解析完整 Source Map JSON（对象或字符串）。
 * @param {object|string} input
 */
export function parseSourceMap(input) {
  const map = typeof input === 'string' ? JSON.parse(input) : input;
  if (!map || typeof map !== 'object') {
    throw new TypeError('SourceMap: 不是有效对象');
  }
  if (map.version !== 3) {
    throw new Error(`SourceMap: 仅支持 version 3，收到 ${String(map.version)}`);
  }
  if (typeof map.mappings !== 'string') {
    throw new TypeError('SourceMap: 缺少 mappings 字符串');
  }

  const sources = Array.isArray(map.sources) ? map.sources : [];
  const segments = parseMappings(map.mappings);

  for (const segment of segments) {
    if (segment.originKind === 'no-original') continue;
    const source = sources[segment.sourceIndex];
    if (isNoOriginSource(source)) {
      segment.originKind = 'no-original';
      segment.reason = 'explicit-source-marker';
      segment.source = typeof source === 'string' ? source : null;
      segment.sourceLine = null;
      segment.sourceColumn = null;
    } else {
      segment.source = typeof source === 'string' ? source : null;
      if (segment.source === null) {
        segment.originKind = 'no-original';
        segment.reason = 'missing-source-entry';
      }
    }
  }

  /** @type {Map<number, typeof segments>} */
  const byGeneratedLine = new Map();
  for (const segment of segments) {
    const list = byGeneratedLine.get(segment.generatedLine);
    if (list) list.push(segment);
    else byGeneratedLine.set(segment.generatedLine, [segment]);
  }
  for (const list of byGeneratedLine.values()) {
    list.sort((a, b) => a.generatedColumn - b.generatedColumn);
  }

  return {
    map,
    sources,
    segments,
    byGeneratedLine,
    /** 便捷查询：某生成行上的 segment（已按列排序）。 */
    segmentsOnLine(line) {
      return byGeneratedLine.get(line) ?? [];
    },
  };
}
