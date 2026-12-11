// js/locator.js
// 纯本地、零依赖。单次扫描 UTF-8 字节流，建立“原始字节偏移 <-> 0 基 UTF-16 列”索引，
// 并维护调试点（标记）注册表。扫描之后的所有定位查询都不再触碰输入字节。
//
// 设计约束（对应题面）：
//   1. 每个输入字节在整次扫描中恰好被消费一次 -> decodedBytes === bytes.length；
//   2. 标记只允许落在码点边界（含行尾 n），代理对的后项列/序列内部偏移一律拒绝；
//   3. 公开诊断记录只暴露 {draft, line, column} 三个字段，字节偏移与标记 ID 留在内部注册表；
//   4. 同一批标记按任意查询顺序定位，结果只依赖索引，不依赖顺序。

const REPLACEMENT = 0xfffd;

function utf16Width(codePoint) {
  return codePoint >= 0x10000 ? 2 : 1;
}

function encodeUtf16(codePoint) {
  if (codePoint >= 0x10000) {
    const v = codePoint - 0x10000;
    return [0xd800 + (v >> 10), 0xdc00 + (v & 0x3ff)];
  }
  return [codePoint];
}

function fromCodeUnitsChunked(codeUnits) {
  // 避免大数组触发展开参数上限，分块构造字符串。
  const CHUNK = 0x8000;
  let out = '';
  for (let i = 0; i < codeUnits.length; i += CHUNK) {
    out += String.fromCharCode.apply(String, codeUnits.subarray(i, i + CHUNK));
  }
  return out;
}

/**
 * 单次扫描建立索引。非法字节按 WHATWG UTF-8 解码语义产出 U+FFFD：
 *  - 行尾字节不足（截断）：先导与已读到的合法续字节整体折合一个 U+FFFD；
 *  - 续字节超界（非行尾）：先导与此前已读出的合法续字节折合一个 U+FFFD，
 *    触发失败的字节下一轮重新按自身处理；
 *  - 孤立续字节、0xC0/0xC1、0xF5-0xFF：单字节 U+FFFD。
 */
export function buildUtf8Index(bytes) {
  if (!(bytes instanceof Uint8Array)) {
    throw new TypeError('bytes 必须是 Uint8Array（原始 UTF-8 字节）');
  }
  const n = bytes.length;
  const codeUnits = [];
  const offsetToColumn = new Map();
  const columnToOffset = new Map();

  let column = 0;
  let i = 0;
  let decodedBytes = 0;
  let invalidSequences = 0;

  function emit(codePoint, start, consumed) {
    offsetToColumn.set(start, column);
    columnToOffset.set(column, start);
    const units = encodeUtf16(codePoint);
    for (const u of units) codeUnits.push(u);
    column += units.length;
    decodedBytes += consumed;
  }

  function emitReplacement(start, consumed) {
    invalidSequences += 1;
    emit(REPLACEMENT, start, consumed);
  }

  // 尝试多字节序列；needed=序列总长，首续字节允许范围 [firstLo, firstHi]，其余续字节 0x80-0xBF。
  // 严格按 WHATWG UTF-8 状态机：
  //  - 行尾字节不足（end-of-stream）：先导连同已读到的合法续字节整体折合一个 U+FFFD；
  //  - 续字节超界（非行尾）：先导折合一个 U+FFFD，此前已读出的合法续字节随本次状态一并消费，
  //    只有触发失败的那个字节留给下一轮重新判定（reprocess）。
  function trySequence(needed, firstLo, firstHi, leadValue) {
    for (let k = 1; k <= needed - 1; k += 1) {
      if (i + k >= n) {
        const consumed = k; // 先导 + (k-1) 个已读合法续字节
        emitReplacement(i, consumed);
        i += consumed;
        return;
      }
      const cb = bytes[i + k];
      const lo = k === 1 ? firstLo : 0x80;
      const hi = k === 1 ? firstHi : 0xbf;
      if (cb < lo || cb > hi) {
        // 消费先导 + 此前 k-1 个合法续字节，折合一个 U+FFFD；bytes[i+k] 下一轮重新判定。
        const consumed = k;
        emitReplacement(i, consumed);
        i += consumed;
        return;
      }
    }
    let cp = leadValue;
    for (let k = 1; k <= needed - 1; k += 1) {
      cp = cp * 0x40 + (bytes[i + k] & 0x3f);
    }
    emit(cp, i, needed);
    i += needed;
  }

  while (i < n) {
    const b = bytes[i];
    if (b < 0x80) {
      emit(b, i, 1);
      i += 1;
    } else if (b >= 0xc2 && b <= 0xdf) {
      trySequence(2, 0x80, 0xbf, b & 0x1f);
    } else if (b === 0xe0) {
      trySequence(3, 0xa0, 0xbf, 0);
    } else if (b === 0xed) {
      trySequence(3, 0x80, 0x9f, 0x0d); // 拒绝 UTF-16 代理区码点
    } else if (b >= 0xe1 && b <= 0xef) {
      trySequence(3, 0x80, 0xbf, b - 0xe0);
    } else if (b === 0xf0) {
      trySequence(4, 0x90, 0xbf, 0);
    } else if (b === 0xf4) {
      trySequence(4, 0x80, 0x8f, 0x04); // 拒绝超过 U+10FFFF 的码点
    } else if (b >= 0xf1 && b <= 0xf3) {
      trySequence(4, 0x80, 0xbf, b - 0xf0);
    } else {
      // 0x80-0xBF 孤立续字节、0xC0/0xC1 过长先导、0xF5-0xFF 非法先导。
      emitReplacement(i, 1);
      i += 1;
    }
  }

  // 行尾偏移 n 也是合法边界（列 = UTF-16 码元总数）。
  offsetToColumn.set(n, column);
  columnToOffset.set(column, n);

  // 可标记边界 = 码点起点（含替换序列起点）与行尾；多字节序列内部偏移不在其中。
  const boundaries = new Set(offsetToColumn.keys());

  return {
    bytes,
    length: n,
    text: fromCodeUnitsChunked(Uint16Array.from(codeUnits)),
    columnCount: column,
    offsetToColumn,
    columnToOffset,
    boundaries,
    invalidSequences,
    decodedBytes,
  };
}

function isNonEmptyString(v) {
  return typeof v === 'string' && v.length > 0;
}

/**
 * 稿件与调试点注册中心。所有结构使用 Map/Set，避免原型链污染；
 * 公开输出走 toDiagnostic() 白名单字段，不直接外传内部对象。
 */
export class DraftLocator {
  #drafts = new Map();
  #markers = new Map();
  #markersByOffset = new Map();
  #forwardQueries = 0;
  #reverseQueries = 0;

  addDraft(draftId, bytes, options = {}) {
    if (!isNonEmptyString(draftId)) throw new TypeError('draftId 必须是非空字符串');
    if (this.#drafts.has(draftId)) throw new Error(`稿件已存在: ${draftId}`);
    const line = Number.isInteger(options.line) && options.line >= 1 ? options.line : 1;
    const machine = isNonEmptyString(options.machine) ? options.machine : 'unknown';
    const index = buildUtf8Index(bytes);
    this.#drafts.set(draftId, { id: draftId, line, machine, index });
    this.#markersByOffset.set(draftId, new Map());
    return this.getDraftInfo(draftId);
  }

  getDraftInfo(draftId) {
    const d = this.#requireDraft(draftId);
    return {
      id: d.id,
      machine: d.machine,
      line: d.line,
      byteLength: d.index.length,
      columnCount: d.index.columnCount,
      invalidSequences: d.index.invalidSequences,
      decodedBytes: d.index.decodedBytes,
      markerCount: this.#markersByOffset.get(draftId).size,
    };
  }

  listDrafts() {
    return [...this.#drafts.keys()].map((id) => this.getDraftInfo(id));
  }

  /** 登记调试点；offset 必须是码点边界或行尾，否则抛 RangeError。 */
  addMarker(markerId, draftId, byteOffset) {
    if (!isNonEmptyString(markerId)) throw new TypeError('markerId 必须是非空字符串');
    if (this.#markers.has(markerId)) throw new Error(`标记已存在: ${markerId}`);
    const d = this.#requireDraft(draftId);
    if (!Number.isInteger(byteOffset) || byteOffset < 0 || byteOffset > d.index.length) {
      throw new RangeError(`偏移越界: ${byteOffset}`);
    }
    if (!d.index.boundaries.has(byteOffset)) {
      throw new RangeError(`偏移 ${byteOffset} 不是字符边界，拒绝落标记（稿 ${draftId}）`);
    }
    this.#markers.set(markerId, { id: markerId, draftId, offset: byteOffset });
    const byOffset = this.#markersByOffset.get(draftId);
    if (!byOffset.has(byteOffset)) byOffset.set(byteOffset, []);
    byOffset.get(byteOffset).push(markerId);
    return { markerId, draftId, byteOffset };
  }

  listMarkers(draftId) {
    this.#requireDraft(draftId);
    const byOffset = this.#markersByOffset.get(draftId);
    const rows = [];
    for (const [offset, ids] of byOffset) {
      for (const id of ids) rows.push({ markerId: id, draftId, byteOffset: offset });
    }
    return rows.sort((a, b) => a.byteOffset - b.byteOffset || a.markerId.localeCompare(b.markerId));
  }

  /** 正向定位：原始 UTF-8 字节偏移 -> {1 基行号, 0 基 UTF-16 列}。不再解码任何字节。 */
  locate(draftId, byteOffset) {
    const d = this.#requireDraft(draftId);
    const column = d.index.offsetToColumn.get(byteOffset);
    if (column === undefined) {
      throw new RangeError(`偏移 ${byteOffset} 无法定位（非字符边界或越界，稿 ${draftId}）`);
    }
    this.#forwardQueries += 1;
    return { line: d.line, column };
  }

  /** 反向定位：0 基 UTF-16 列 -> 原始字节偏移与该位置登记的标记。代理对后项列会被拒绝。 */
  locateBack(draftId, column) {
    const d = this.#requireDraft(draftId);
    if (!Number.isInteger(column) || column < 0 || column > d.index.columnCount) {
      throw new RangeError(`列越界: ${column}`);
    }
    const offset = d.index.columnToOffset.get(column);
    if (offset === undefined) {
      throw new RangeError(`列 ${column} 落在补充平面字符的代理对内部，没有对应字节边界`);
    }
    this.#reverseQueries += 1;
    const markerIds = (this.#markersByOffset.get(draftId).get(offset) || []).slice();
    return { offset, markerIds };
  }

  /** 公开诊断记录：白名单三字段，不含字节偏移、标记 ID、机器名等内部信息。 */
  toDiagnostic(markerId) {
    const m = this.#requireMarker(markerId);
    const d = this.#requireDraft(m.draftId);
    const column = d.index.offsetToColumn.get(m.offset);
    return { draft: m.draftId, line: d.line, column };
  }

  /** 解码预算核验：所有稿件累计实际解码字节数与行总长；查询不增加该计数。 */
  budget() {
    let decodedBytes = 0;
    let lineLength = 0;
    for (const d of this.#drafts.values()) {
      decodedBytes += d.index.decodedBytes;
      lineLength += d.index.length;
    }
    return {
      decodedBytes,
      lineLength,
      withinOnePass: decodedBytes <= lineLength,
      exactOnePass: decodedBytes === lineLength,
      forwardQueries: this.#forwardQueries,
      reverseQueries: this.#reverseQueries,
    };
  }

  #requireDraft(draftId) {
    const d = this.#drafts.get(draftId);
    if (!d) throw new Error(`未知稿件: ${draftId}`);
    return d;
  }

  #requireMarker(markerId) {
    const m = this.#markers.get(markerId);
    if (!m) throw new Error(`未知标记: ${markerId}`);
    return m;
  }
}

/**
 * 防御性 JSON 摄取：严格形状校验、仅认自有属性、拒绝原型危险键名。
 * 输入完全来自本地合成数据文件。
 */
export function ingestSamples(locator, jsonText) {
  const data = JSON.parse(jsonText);
  if (!data || typeof data !== 'object' || Array.isArray(data)) {
    throw new TypeError('样例根节点必须是对象');
  }
  const FORBIDDEN = new Set(['__proto__', 'constructor', 'prototype']);
  const drafts = data.drafts;
  if (!Array.isArray(drafts)) throw new TypeError('drafts 必须是数组');

  for (const draft of drafts) {
    if (!draft || typeof draft !== 'object' || Array.isArray(draft)) throw new TypeError('稿件必须是对象');
    if (FORBIDDEN.has(draft.id)) throw new TypeError('稿件 id 使用了保留键名');
    let bytes;
    if (Array.isArray(draft.hex)) {
      if (!draft.hex.every((v) => Number.isInteger(v) && v >= 0 && v <= 255)) {
        throw new TypeError(`稿件 ${draft.id} 的 hex 必须是 0-255 整数数组`);
      }
      bytes = Uint8Array.from(draft.hex);
    } else if (typeof draft.text === 'string') {
      bytes = new TextEncoder().encode(draft.text);
    } else {
      throw new TypeError(`稿件 ${draft.id} 必须提供 text 或 hex`);
    }
    locator.addDraft(draft.id, bytes, { line: draft.line, machine: draft.machine });

    if (draft.markers !== undefined) {
      if (!Array.isArray(draft.markers)) throw new TypeError('markers 必须是数组');
      for (const marker of draft.markers) {
        if (!marker || typeof marker !== 'object' || Array.isArray(marker)) {
          throw new TypeError('标记必须是对象');
        }
        if (FORBIDDEN.has(marker.id)) throw new TypeError('标记 id 使用了保留键名');
        if (!Object.prototype.hasOwnProperty.call(marker, 'offset') || !Number.isInteger(marker.offset)) {
          throw new TypeError('标记 offset 必须是整数');
        }
        locator.addMarker(marker.id, draft.id, marker.offset);
      }
    }
  }
  return locator;
}
