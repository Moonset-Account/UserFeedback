// 纯本地模块：解析 Source Map Revision 3 的 mappings，
// 支持把生成文件中的 (line, column) 定位回源稿（0 基/1 基均显式标注）。
import { decodeSegment } from './vlq.js';

/**
 * 解析 mappings 字符串，返回每个生成行上的有序映射段数组。
 * 每段形如：
 *   { generatedColumn, sourceIndex, sourceLine0, sourceColumn0, nameIndex }
 * 只有生成列、没有源信息的段（字段数为 1）不带 sourceIndex。
 *
 * @param {string} mappings
 * @returns {Array<Array<object>>} 下标即生成行号（0 基）
 */
export function parseMappings(mappings) {
  if (typeof mappings !== 'string' || mappings.length === 0) {
    throw new Error('mappings 必须是非空字符串');
  }

  const lines = mappings.split(';');
  const result = [];

  // 跨分号（生成行）保持累计的源索引、源行、源列、名称。
  let sourceIndex = 0;
  let sourceLine0 = 0;
  let sourceColumn0 = 0;
  let nameIndex = 0;

  for (const line of lines) {
    // 跨逗号（同一生成行的多个段）只累计生成列，
    // 生成列在新生成行开始时重置为 0。
    let generatedColumn = 0;
    const segments = [];

    if (line.length > 0) {
      for (const segmentText of line.split(',')) {
        const fields = decodeSegment(segmentText);
        generatedColumn += fields[0];

        if (fields.length >= 4) {
          sourceIndex += fields[1];
          sourceLine0 += fields[2];
          sourceColumn0 += fields[3];
          const entry = {
            generatedColumn,
            sourceIndex,
            sourceLine0,
            sourceColumn0,
          };
          if (fields.length === 5) {
            nameIndex += fields[4];
            entry.nameIndex = nameIndex;
          }
          segments.push(entry);
        } else {
          // 仅含生成列的段：代表该列没有源映射，仍保留以便边界查找。
          segments.push({ generatedColumn });
        }
      }
    }

    result.push(segments);
  }

  return result;
}

/**
 * 在某一生成行的有序段中，用二分查找列号不大于 targetColumn 的最后一个
 * 带源信息的段（Source Map 的定位语义：取列前缀区间）。
 */
function findSegmentForColumn(segments, targetColumn) {
  let lo = 0;
  let hi = segments.length - 1;
  let answer = null;

  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const seg = segments[mid];
    if (seg.generatedColumn <= targetColumn) {
      if (seg.sourceIndex !== undefined) answer = seg;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  return answer;
}

/**
 * 把生成文件坐标定位回源稿。
 * @param {object} sourceMap 完整 source map JSON 对象
 * @param {{ line: number, column: number }} generatedPoint 均为 1 基
 * @returns {{ source: string, sourceLine: number, sourceColumn: number, symbol: string|null }}
 *          sourceLine/sourceColumn 为 1 基
 */
export function locateGeneratedPoint(sourceMap, generatedPoint) {
  if (!sourceMap || typeof sourceMap !== 'object') {
    throw new Error('缺少 source map 对象');
  }
  if (!Array.isArray(sourceMap.sources) || sourceMap.sources.length === 0) {
    throw new Error('source map 的 sources 非法');
  }

  const line1 = generatedPoint.line;
  const column1 = generatedPoint.column;
  if (!Number.isInteger(line1) || line1 < 1 ||
      !Number.isInteger(column1) || column1 < 1) {
    throw new Error('生成文件坐标必须是 >=1 的整数（1 基）');
  }

  const parsed = parseMappings(sourceMap.mappings);
  const line0 = line1 - 1;
  const column0 = column1 - 1;

  if (line0 >= parsed.length) {
    throw new Error(`生成行 ${line1} 超出 mappings 行数 ${parsed.length}`);
  }

  const segment = findSegmentForColumn(parsed[line0], column0);
  if (!segment) {
    throw new Error(`生成坐标 (${line1}, ${column1}) 找不到任何源映射段`);
  }
  if (segment.sourceIndex < 0 || segment.sourceIndex >= sourceMap.sources.length) {
    throw new Error(`源索引 ${segment.sourceIndex} 越界`);
  }

  let symbol = null;
  if (segment.nameIndex !== undefined &&
      Array.isArray(sourceMap.names) &&
      segment.nameIndex >= 0 &&
      segment.nameIndex < sourceMap.names.length) {
    symbol = sourceMap.names[segment.nameIndex];
  }

  return {
    source: sourceMap.sources[segment.sourceIndex],
    sourceLine: segment.sourceLine0 + 1,
    sourceColumn: segment.sourceColumn0 + 1,
    symbol,
  };
}

/**
 * 从源稿文本中提取指定 1 基行上声明的函数名；取不到时返回 null。
 * 仅做本地静态文本分析，不执行源稿。
 */
export function extractFunctionSymbolAt(sourceText, sourceLine1) {
  if (typeof sourceText !== 'string') return null;
  const lines = sourceText.split('\n');
  if (sourceLine1 < 1 || sourceLine1 > lines.length) return null;
  const line = lines[sourceLine1 - 1];

  // function name(
  let m = line.match(/\bfunction\s+([A-Za-z_$][\w$]*)\s*\(/);
  if (m) return m[1];

  // const/let/var name = function / (...) =>
  m = line.match(/\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=/);
  if (m) return m[1];

  return null;
}
