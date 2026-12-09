/*!
 * StackLocation —— 本地堆栈定位共享核心（零依赖，Node / 浏览器通用）
 *
 * 两种包共用同一套堆栈解析与坐标约定：
 *   - 内部定位包：标准 Source Map v3（VLQ mappings + sourcesContent），走 decodeMappings 段查找；
 *   - 公开客户摘要：极简行表 [[generatedLine1Based, unitIndex, originalLine1Based], ...]，
 *     只含单元名称与原始行列，绝不含原文。
 *
 * 坐标约定：Source Map 内部坐标为 0-based（gLine0/gCol0/oLine0/oCol0）；
 * 面向用户的行列一律 1-based。V8 格式化堆栈中的行号为 1-based；列号约定由
 * detectColumnConvention() 在真实 V8（Node/Chrome）中实测确定，默认按 1-based 处理。
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.StackLocation = factory();
  }
})(typeof self !== 'undefined' ? self : (typeof globalThis !== 'undefined' ? globalThis : this), function () {
  'use strict';

  var PUBLIC_SUMMARY_MAX_BYTES = 2048; // 公开摘要硬上限 2 KiB

  // ---------------------------------------------------------------- VLQ
  var VLQ_ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
  var VLQ_VALUE = new Map();
  for (var i = 0; i < VLQ_ALPHABET.length; i++) VLQ_VALUE.set(VLQ_ALPHABET.charAt(i), i);

  function decodeVLQ(str, pos) {
    var result = 0;
    var shift = 0;
    var digit;
    var continuation;
    do {
      if (pos >= str.length) throw new Error('VLQ 解码越界');
      digit = VLQ_VALUE.get(str.charAt(pos++));
      if (digit === undefined) throw new Error('非法 VLQ 字符: ' + str.charAt(pos - 1));
      continuation = digit & 32;
      result += (digit & 31) << shift;
      shift += 5;
    } while (continuation);
    var negative = result & 1;
    result = result >> 1;
    return { value: negative ? -result : result, next: pos };
  }

  function encodeVLQ(value) {
    var n = value < 0 ? ((-value) << 1) | 1 : value << 1;
    var out = '';
    do {
      var digit = n & 31;
      n = n >>> 5;
      if (n > 0) digit |= 32;
      out += VLQ_ALPHABET.charAt(digit);
    } while (n > 0);
    return out;
  }

  /**
   * 解码 Source Map v3 mappings 字符串。
   * 返回 lines: 每个生成行一个数组，段为绝对坐标
   *   { gCol(0-based), s(源索引), oLine(0-based), oCol(0-based), name? }
   */
  function decodeMappings(mappings) {
    var lines = String(mappings || '').split(';');
    var out = [];
    var state = { gCol: 0, s: 0, oLine: 0, oCol: 0, name: 0 };
    for (var li = 0; li < lines.length; li++) {
      var lineStr = lines[li];
      var segments = [];
      if (lineStr.length === 0) { out.push(segments); continue; }
      var pos = 0;
      var gCol = 0; // 生成列每行重置
      while (pos < lineStr.length) {
        var d1 = decodeVLQ(lineStr, pos); pos = d1.next;
        gCol += d1.value;
        var seg = { gCol: gCol };
        if (pos < lineStr.length && lineStr.charAt(pos) !== ',') {
          var d2 = decodeVLQ(lineStr, pos); pos = d2.next;
          state.s += d2.value;
          var d3 = decodeVLQ(lineStr, pos); pos = d3.next;
          state.oLine += d3.value;
          var d4 = decodeVLQ(lineStr, pos); pos = d4.next;
          state.oCol += d4.value;
          seg.s = state.s;
          seg.oLine = state.oLine;
          seg.oCol = state.oCol;
          if (pos < lineStr.length && lineStr.charAt(pos) !== ',') {
            var d5 = decodeVLQ(lineStr, pos); pos = d5.next;
            state.name += d5.value;
            seg.name = state.name;
          }
        }
        segments.push(seg);
        if (lineStr.charAt(pos) === ',') pos++;
      }
      out.push(segments);
    }
    return out;
  }

  /** 把绝对段数组编码回 mappings 字符串（构建器使用，测试也可往返验证）。 */
  function encodeMappings(linesOfSegments) {
    var state = { gCol: 0, s: 0, oLine: 0, oCol: 0, name: 0 };
    var lineStrings = [];
    for (var li = 0; li < linesOfSegments.length; li++) {
      var segs = linesOfSegments[li] || [];
      var parts = [];
      var gCol = 0;
      for (var si = 0; si < segs.length; si++) {
        var seg = segs[si];
        var fields = [encodeVLQ(seg.gCol - gCol)];
        gCol = seg.gCol;
        if (seg.s !== undefined) {
          fields.push(encodeVLQ(seg.s - state.s)); state.s = seg.s;
          fields.push(encodeVLQ(seg.oLine - state.oLine)); state.oLine = seg.oLine;
          fields.push(encodeVLQ(seg.oCol - state.oCol)); state.oCol = seg.oCol;
          if (seg.name !== undefined) {
            fields.push(encodeVLQ(seg.name - state.name)); state.name = seg.name;
          }
        }
        parts.push(fields.join(''));
      }
      lineStrings.push(parts.join(','));
    }
    return lineStrings.join(';');
  }

  /** Source Map 对象 -> 扁平记录（供段查找）。 */
  function sourceMapToRecords(sm) {
    var decoded = decodeMappings(sm.mappings);
    var records = [];
    for (var gl0 = 0; gl0 < decoded.length; gl0++) {
      var segs = decoded[gl0];
      for (var i = 0; i < segs.length; i++) {
        var seg = segs[i];
        if (seg.s === undefined) continue;
        records.push({
          gl: gl0,
          gc: seg.gCol,
          unit: sm.sources[seg.s] || ('<source#' + seg.s + '>'),
          ol: seg.oLine,
          oc: seg.oCol
        });
      }
    }
    records.sort(compareRecords);
    return records;
  }

  function compareRecords(a, b) {
    if (a.gl !== b.gl) return a.gl - b.gl;
    return a.gc - b.gc;
  }

  // ---------------------------------------------------------------- 堆栈解析
  /**
   * 解析 V8/Chrome/Node 风格堆栈文本。
   * 返回帧数组：{ raw, fn, file, line(1-based), col(打印原值) }
   * 兼容：`at fn (url:l:c)`、`at url:l:c`、以及带 eval 前缀的尾部坐标。
   */
  function parseStack(text) {
    var frames = [];
    if (!text || typeof text !== 'string') return frames;
    var lines = text.split('\n');
    for (var i = 0; i < lines.length; i++) {
      var line = lines[i].trim();
      if (line.indexOf('at ') !== 0) continue;
      var rest = line.slice(3).trim();
      // 形式一：`fn (location:line:col)`，location 内部允许嵌套括号（eval 帧）
      var m = rest.match(/^(?:(.+?)\s+)?\((.*):(\d+):(\d+)\)\s*$/);
      if (m) {
        frames.push({ raw: line, fn: m[1] ? m[1].trim() : null, file: m[2], line: Number(m[3]), col: Number(m[4]) });
        continue;
      }
      // 形式二：无函数名 `location:line:col`
      m = rest.match(/^(.*):(\d+):(\d+)$/);
      if (m) {
        frames.push({ raw: line, fn: null, file: m[1], line: Number(m[2]), col: Number(m[3]) });
      }
    }
    return frames;
  }

  /** 从堆栈帧的 file URL 中识别本实验室构建通道 A/B。 */
  function channelOfFile(file) {
    if (!file) return null;
    var m = String(file).match(/app\.build([AB])\.js(?:\?|$)/);
    return m ? m[1] : null;
  }

  // ---------------------------------------------------------------- 列约定校准
  /**
   * 在真实 V8 运行时中实测堆栈列号约定。
   * 构造一行 `  ZQMARKER();`（标记起始 0-based 列 = 2），读取未定义调用帧的列号：
   *   打印列 == 3 -> 'v8-1based'（堆栈列是 1-based，gCol0 = col - 1）
   *   打印列 == 2 -> 'zero-based'（gCol0 = col）
   */
  function detectColumnConvention() {
    var marker = 'ZQCOLBAZ';
    var markerZeroIndex = 2; // 两个前导空格
    var source = 'function __zqColCalib() {\n  ' + marker + '();\n}\n__zqColCalib();\n';
    var stack = null;
    try {
      var fn = new Function(source); // eslint-disable-line no-new-func
      fn();
    } catch (e) {
      stack = e && e.stack ? e.stack : String(e);
    }
    var frameLine = '';
    var printedCol = null;
    if (stack) {
      var sl = String(stack).split('\n').filter(function (l) { return l.indexOf('__zqColCalib') !== -1; })[0] || '';
      frameLine = sl.trim();
      var m = frameLine.match(/:(\d+):(\d+)\)?\s*$/);
      if (m) printedCol = Number(m[2]);
    }
    var convention = 'unknown';
    if (printedCol === markerZeroIndex + 1) convention = 'v8-1based';
    else if (printedCol === markerZeroIndex) convention = 'zero-based';
    return { convention: convention, printedCol: printedCol, markerZeroIndex: markerZeroIndex, frameLine: frameLine };
  }

  function stackColToGenerated0(colRaw, columnZeroBased) {
    return columnZeroBased ? colRaw : colRaw - 1; // 默认 V8 打印列按 1-based
  }

  // ---------------------------------------------------------------- 构建指纹
  /**
   * 校验摘要与堆栈所属构建是否一致。
   * expected: { buildId: string, channel?: 'A'|'B' }
   */
  function checkBuildMatch(summary, expected) {
    if (!summary || typeof summary !== 'object') return { ok: false, code: 'BAD_PACKAGE', reason: '摘要不是有效对象' };
    if (!summary.buildId) return { ok: false, code: 'BAD_PACKAGE', reason: '摘要缺少 buildId' };
    if (expected && expected.buildId && summary.buildId !== expected.buildId) {
      return {
        ok: false,
        code: 'BUILD_MISMATCH',
        reason: '摘要 buildId=' + summary.buildId + ' 与堆栈构建 buildId=' + expected.buildId + ' 不一致；旧摘要不得沿用'
      };
    }
    if (expected && expected.channel && summary.channel && summary.channel !== expected.channel) {
      return { ok: false, code: 'BUILD_MISMATCH', reason: '通道不一致: summary=' + summary.channel + ' stack=' + expected.channel };
    }
    if (expected && expected.fileChannel && summary.channel && summary.channel !== expected.fileChannel) {
      return { ok: false, code: 'BUILD_MISMATCH', reason: '堆栈文件通道 ' + expected.fileChannel + ' 与摘要通道 ' + summary.channel + ' 不一致' };
    }
    return { ok: true, buildId: summary.buildId };
  }

  /** 带构建指纹的摘要缓存：按 buildId 存取，拒绝把旧摘要当新摘要使用。 */
  function createSummaryCache() {
    var store = new Map();
    return {
      put: function (summary) {
        var check = checkBuildMatch(summary, null);
        if (!check.ok) throw new Error(check.reason);
        store.set(summary.buildId, summary);
        return summary.buildId;
      },
      get: function (buildId) { return store.has(buildId) ? store.get(buildId) : null; },
      mapStack: function (stack, expected, opts) {
        var s = store.get(expected && expected.buildId);
        if (!s) return { ok: false, code: 'NO_SUMMARY', reason: '缓存中没有 buildId=' + (expected && expected.buildId) + ' 的公开摘要' };
        return mapStackWithSummary(stack, s, expected, opts);
      },
      size: function () { return store.size; }
    };
  }

  // ---------------------------------------------------------------- 记录查找
  function findSegment(recordsByLine, gl0, gc0) {
    var list = recordsByLine.get(gl0);
    if (!list || list.length === 0) return null;
    var lo = 0;
    var hi = list.length - 1;
    var ans = null;
    while (lo <= hi) {
      var mid = (lo + hi) >> 1;
      if (list[mid].gc <= gc0) { ans = list[mid]; lo = mid + 1; }
      else hi = mid - 1;
    }
    return ans;
  }

  function groupRecordsByLine(records) {
    var map = new Map();
    for (var i = 0; i < records.length; i++) {
      var r = records[i];
      if (!map.has(r.gl)) map.set(r.gl, []);
      map.get(r.gl).push(r);
    }
    map.forEach(function (list) { list.sort(compareRecords); });
    return map;
  }

  function finalizeMapped(kind, buildId, frame, loc0, extra) {
    return {
      status: 'mapped',
      via: kind,
      buildId: buildId || null,
      fn: frame.fn,
      unit: loc0.unit,
      line: loc0.ol + 1,   // 0-based -> 1-based 原始行
      column: loc0.oc + 1, // 0-based -> 1-based 原始列
      generatedLine: frame.line,
      generatedColumnRaw: frame.col,
      generatedColumn0: loc0.gc0,
      rawFrame: frame.raw,
      extra: extra || null
    };
  }

  /**
   * 用内部 Source Map v3 包映射单条堆栈。
   * @param stackText 完整堆栈字符串
   * @param sourceMap 内部定位包（含 mappings / sources / sourcesContent）
   * @param expected {buildId?, channel?, fileChannel?} 构建指纹校验
   * @param opts {frameIndex=0, columnZeroBased=false}
   */
  function mapStackWithSourceMap(stackText, sourceMap, expected, opts) {
    opts = opts || {};
    var frames = parseStack(stackText);
    if (frames.length === 0) return { ok: false, code: 'NO_FRAMES', reason: '未能从堆栈文本解析出任何帧', results: [] };
    var idx = opts.frameIndex || 0;
    var frame = frames[idx];
    if (!frame) return { ok: false, code: 'FRAME_INDEX_OOR', reason: '帧序号越界: ' + idx, results: frames.map(summarizeFrame) };

    var buildCheck = checkBuildMatch(sourceMap, expected);
    if (!buildCheck.ok) return { ok: false, code: buildCheck.code, reason: buildCheck.reason, results: [] };

    var records = sourceMapToRecords(sourceMap);
    var byLine = groupRecordsByLine(records);
    var gLine0 = frame.line - 1;
    var gCol0 = stackColToGenerated0(frame.col, !!opts.columnZeroBased);
    var seg = findSegment(byLine, gLine0, gCol0);
    if (!seg) {
      return { ok: false, code: 'NO_MAPPING', reason: '生成位置 ' + frame.line + ':' + frame.col + ' 没有可用映射段', frame: summarizeFrame(frame), results: [] };
    }
    var result = finalizeMapped('sourcemap-vlq', sourceMap.buildId || (expected && expected.buildId) || null, frame,
      { unit: seg.unit, ol: seg.ol, oc: seg.oc, gc0: gCol0 },
      { hasSourcesContent: Array.isArray(sourceMap.sourcesContent) });
    return { ok: true, result: result, results: [result], frames: frames.map(summarizeFrame) };
  }

  /**
   * 用公开摘要映射单条堆栈（列保持型行表）。
   * summary.lines 每项 = [generatedLine1Based, unitIndex, originalLine1Based]
   * 构建变换为逐行原样拼接、无列偏移，因此原始 0-based 列 == 生成 0-based 列。
   */
  function mapStackWithSummary(stackText, summary, expected, opts) {
    opts = opts || {};
    if (!summary || summary.format !== 'location-summary/1') {
      return { ok: false, code: 'BAD_SUMMARY', reason: '公开摘要格式不是 location-summary/1' };
    }
    var frames = parseStack(stackText);
    if (frames.length === 0) return { ok: false, code: 'NO_FRAMES', reason: '未能从堆栈文本解析出任何帧', results: [] };
    var idx = opts.frameIndex || 0;
    var frame = frames[idx];
    if (!frame) return { ok: false, code: 'FRAME_INDEX_OOR', reason: '帧序号越界: ' + idx, results: frames.map(summarizeFrame) };

    var buildCheck = checkBuildMatch(summary, expected);
    if (!buildCheck.ok) return { ok: false, code: buildCheck.code, reason: buildCheck.reason, results: [] };

    var entry = null;
    for (var i = 0; i < summary.lines.length; i++) {
      if (summary.lines[i][0] === frame.line) { entry = summary.lines[i]; break; }
    }
    if (!entry) {
      return { ok: false, code: 'NO_GENERATED_LINE', reason: '公开摘要中没有生成行 ' + frame.line + ' 的行表记录（可能是生成专用行或摘要不匹配该构建）', frame: summarizeFrame(frame), results: [] };
    }
    var unitName = summary.units[entry[1]];
    if (!unitName) return { ok: false, code: 'BAD_SUMMARY', reason: '单元索引越界: ' + entry[1], results: [] };
    var gCol0 = stackColToGenerated0(frame.col, !!opts.columnZeroBased);
    var result = finalizeMapped('summary-line-table', summary.buildId, frame,
      { unit: unitName, ol: entry[2] - 1, oc: gCol0, gc0: gCol0 },
      { note: '公开包仅含单元名称与原始行列，不含原文' });
    return { ok: true, result: result, results: [result], frames: frames.map(summarizeFrame) };
  }

  /** 映射堆栈中所有属于本实验室 bundle 的帧（双包一致性比对用）。 */
  function mapAllBundleFrames(stackText, pkg, kind, expected, opts) {
    var frames = parseStack(stackText);
    var out = [];
    for (var i = 0; i < frames.length; i++) {
      if (!channelOfFile(frames[i].file)) continue;
      var callOpts = Object.assign({}, opts, { frameIndex: i });
      var r = kind === 'internal'
        ? mapStackWithSourceMap(stackText, pkg, expected, callOpts)
        : mapStackWithSummary(stackText, pkg, expected, callOpts);
      if (r.ok) out.push(r.result);
      else out.push({ status: 'error', frameIndex: i, code: r.code, reason: r.reason, frame: summarizeFrame(frames[i]) });
    }
    return out;
  }

  function summarizeFrame(f) {
    return { fn: f.fn, file: f.file, line: f.line, col: f.col, channel: channelOfFile(f.file) };
  }

  /** 字节长度（浏览器与 Node 均可用）。 */
  function byteLength(text) {
    if (typeof Buffer !== 'undefined' && Buffer.byteLength) return Buffer.byteLength(String(text), 'utf8');
    return new TextEncoder().encode(String(text)).length;
  }

  return {
    PUBLIC_SUMMARY_MAX_BYTES: PUBLIC_SUMMARY_MAX_BYTES,
    VLQ_ALPHABET: VLQ_ALPHABET,
    decodeVLQ: decodeVLQ,
    encodeVLQ: encodeVLQ,
    decodeMappings: decodeMappings,
    encodeMappings: encodeMappings,
    sourceMapToRecords: sourceMapToRecords,
    parseStack: parseStack,
    channelOfFile: channelOfFile,
    detectColumnConvention: detectColumnConvention,
    stackColToGenerated0: stackColToGenerated0,
    checkBuildMatch: checkBuildMatch,
    createSummaryCache: createSummaryCache,
    mapStackWithSourceMap: mapStackWithSourceMap,
    mapStackWithSummary: mapStackWithSummary,
    mapAllBundleFrames: mapAllBundleFrames,
    byteLength: byteLength
  };
});
