// 堆栈帧 → SourceMap 归因。
//
// 核心规则（修复点）：
//   生成位置 q 落在“按列排序后、generatedColumn <= q 的最后一个 segment”
//   所开启的区间 [seg.col, nextSeg.col) 内。若该 segment 是显式无原稿段
//   （1 字段 / 哨兵来源），结果必须是 no-original，而不是继续向前借用
//   上一条带原稿的业务 segment 的位置。
//
// 文件末尾保留 buggyBorrowLookup：复现“公开错误卡借用前一条业务语句位置”
// 的旧逻辑，仅供回归测试与页面对比，业务卡片不得调用它。

/**
 * 在某生成行的有序 segment 中，二分查找 generatedColumn <= column 的最后一个。
 * @param {Array<{generatedColumn:number}>} segments
 * @param {number} column 0 基生成列
 * @returns {number} 下标；-1 表示列在第一个 segment 之前
 */
export function findSegmentIndexAtOrBefore(segments, column) {
  let low = 0;
  let high = segments.length - 1;
  let answer = -1;
  while (low <= high) {
    const mid = (low + high) >> 1;
    if (segments[mid].generatedColumn <= column) {
      answer = mid;
      low = mid + 1;
    } else {
      high = mid - 1;
    }
  }
  return answer;
}

/**
 * 把一个浏览器/Node 堆栈帧解析为归因结果。
 *
 * @param {ReturnType<import('./sourcemap.js').parseSourceMap>} sourceMap
 * @param {number} generatedLine 1 基生成行
 * @param {number} generatedColumn 0 基生成列（调用方负责把引擎的 1 基列换算）
 * @returns {{
 *   status:'original'|'no-original'|'before-first'|'empty-line',
 *   generatedLine:number, generatedColumn:number,
 *   segment?:object, interval:{start:number,end:number|null},
 *   source?:string|null, sourceLine?:number|null, sourceColumn?:number|null,
 *   noOriginalReason?:string
 * }}
 */
export function resolveFrame(sourceMap, generatedLine, generatedColumn) {
  if (!Number.isInteger(generatedLine) || generatedLine < 1) {
    throw new RangeError(`generatedLine 必须是 >=1 的整数，收到 ${generatedLine}`);
  }
  if (!Number.isFinite(generatedColumn) || generatedColumn < 0) {
    throw new RangeError(`generatedColumn 必须是 >=0 的数，收到 ${generatedColumn}`);
  }

  const segments = sourceMap.segmentsOnLine(generatedLine);
  if (segments.length === 0) {
    return {
      status: 'empty-line',
      generatedLine,
      generatedColumn,
      interval: { start: 0, end: null },
    };
  }

  const index = findSegmentIndexAtOrBefore(segments, generatedColumn);
  if (index === -1) {
    return {
      status: 'before-first',
      generatedLine,
      generatedColumn,
      interval: { start: -Infinity, end: segments[0].generatedColumn },
    };
  }

  const segment = segments[index];
  const next = segments[index + 1];
  const interval = {
    start: segment.generatedColumn,
    end: next ? next.generatedColumn : null, // null 表示延伸到行尾
  };

  if (segment.originKind === 'no-original') {
    return {
      status: 'no-original',
      generatedLine,
      generatedColumn,
      segment,
      interval,
      source: null,
      sourceLine: null,
      sourceColumn: null,
      noOriginalReason: segment.reason,
    };
  }

  return {
    status: 'original',
    generatedLine,
    generatedColumn,
    segment,
    interval,
    source: segment.source,
    sourceLine: segment.sourceLine,
    sourceColumn: segment.sourceColumn,
  };
}

/**
 * 从 Error.stack 文本中提取指定文件名的第一帧（或全部帧）的行列。
 * 注意：V8/Chromium 堆栈列号是 1 基，SourceMap 生成列是 0 基，
 * 这里返回原始列与换算后的 0 基列，由调用方选择。
 *
 * @param {string} stack
 * @param {string} filename 如 'bundle.js'
 * @returns {Array<{rawLine:number, rawColumn:number, line:number, column:number, fn:string|null}>}
 */
export function parseStackFrames(stack, filename) {
  if (typeof stack !== 'string') return [];
  const escaped = filename.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  // 匹配形如：
  //   at name (bundle.js:1:171)
  //   at name (http://127.0.0.1:port/data/bundle.js:1:171)
  //   at bundle.js:1:171
  // 文件名前允许任意目录/URL 路径前缀（以 / 或 \ 结尾）。
  const frameRe = new RegExp(
    `at (?:([^\\s(]+) \\()?(?:[^\\s()]*[/\\\\])?${escaped}:(\\d+):(\\d+)\\)?`,
    'g',
  );
  const frames = [];
  let match;
  while ((match = frameRe.exec(stack)) !== null) {
    const rawLine = Number(match[2]);
    const rawColumn = Number(match[3]);
    frames.push({
      fn: match[1] ?? null,
      rawLine,
      rawColumn,
      line: rawLine,
      column: Math.max(0, rawColumn - 1), // 1 基 → 0 基
    });
  }
  return frames;
}

/**
 * 【回归对照用，禁止用于正式错误卡】
 * 旧实现：跳过所有无原稿 segment，取列 <= q 的最后一个“带原稿” segment。
 * 当 q 落在包装段区间时，这会借用前一条业务语句（甲/乙）的位置。
 *
 * @param {ReturnType<import('./sourcemap.js').parseSourceMap>} sourceMap
 */
export function buggyBorrowLookup(sourceMap, generatedLine, generatedColumn) {
  const segments = sourceMap
    .segmentsOnLine(generatedLine)
    .filter((segment) => segment.originKind === 'original');
  const index = findSegmentIndexAtOrBefore(segments, generatedColumn);
  if (index === -1) {
    return { status: 'unmapped', generatedLine, generatedColumn };
  }
  const segment = segments[index];
  return {
    status: 'borrowed-original',
    generatedLine,
    generatedColumn,
    source: segment.source,
    sourceLine: segment.sourceLine,
    sourceColumn: segment.sourceColumn,
    borrowedSegmentColumn: segment.generatedColumn,
  };
}
