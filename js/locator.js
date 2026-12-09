// locator.js
// 诊断定位器：同一条编译后的语句有 left / right 两个诊断点，
// 二者行号可能相同，但必须各自定位到原始文本中正确的起始列。
//
// 关键约束：
// 1. 缓存键必须包含“语句 + 左右侧 + 行 + 列”，绝不能仅按行号缓存，
//    否则切换左右诊断点后两次高亮会错误地指向同一列。
// 2. 列号是码点列；含补充平面字符的行，码点列与 UTF-16 下标不同。
// 3. 左右分支反向抵达（先右后左、交替访问）时，已定位的列不得合并。
// 4. 返回数据最小化：只暴露渲染高亮所需字段，不回传整份原始单元。

import {
  codePointColumnToUtf16Index,
  codePointCount,
  sliceByCodePoints,
} from './unicode.js';

export class DiagnosticMetadataError extends Error {
  constructor(message) {
    super(message);
    this.name = 'DiagnosticMetadataError';
  }
}

const SIDES = Object.freeze(['left', 'right']);

function validateSide(side) {
  if (!SIDES.includes(side)) {
    throw new DiagnosticMetadataError(`非法诊断侧: ${String(side)}（只允许 left / right）`);
  }
}

function validateDiagnostic(side, raw) {
  if (raw === null || typeof raw !== 'object') {
    throw new DiagnosticMetadataError(`${side} 诊断元数据必须是对象`);
  }
  const { line, column, length = 0, message = '' } = raw;
  if (!Number.isInteger(line) || line <= 0) {
    throw new DiagnosticMetadataError(`${side}.line 必须是 >=1 的整数，实际 ${String(line)}`);
  }
  if (!Number.isInteger(column) || column < 0) {
    throw new DiagnosticMetadataError(`${side}.column 必须是 >=0 的码点列，实际 ${String(column)}`);
  }
  if (!Number.isInteger(length) || length < 0) {
    throw new DiagnosticMetadataError(`${side}.length 必须是非负整数，实际 ${String(length)}`);
  }
  if (typeof message !== 'string') {
    throw new DiagnosticMetadataError(`${side}.message 必须是字符串`);
  }
  return { line, column, length, message };
}

export class DiagnosticLocator {
  #store;
  #statements = new Map();
  // 缓存键: statementId + '' + side
  #locations = new Map();

  constructor(store) {
    if (!store || typeof store.getLines !== 'function') {
      throw new TypeError('DiagnosticLocator 需要一个 UnitStore 实例');
    }
    this.#store = store;
  }

  // 编译后语句的映射元数据（合成数据）。
  registerStatement(meta) {
    if (meta === null || typeof meta !== 'object') {
      throw new DiagnosticMetadataError('语句元数据必须是对象');
    }
    const { id, unitId, left, right } = meta;
    if (typeof id !== 'string' || id.length === 0) {
      throw new DiagnosticMetadataError('id 必须是非空字符串');
    }
    if (typeof unitId !== 'string' || unitId.length === 0) {
      throw new DiagnosticMetadataError(`语句 ${id} 的 unitId 必须是非空字符串`);
    }
    const l = validateDiagnostic('left', left);
    const r = validateDiagnostic('right', right);
    this.#statements.set(id, { id, unitId, left: l, right: r });
  }

  get cacheSize() {
    return this.#locations.size;
  }

  getStatementMeta(id) {
    const meta = this.#statements.get(id);
    if (!meta) throw new DiagnosticMetadataError(`未注册的语句 id: ${id}`);
    return meta;
  }

  // 并发定位同一诊断点时复用 Promise；不同侧/不同语句永远是不同缓存项。
  async locate(statementId, side) {
    validateSide(side);
    const cacheKey = `${statementId}${side}`;
    const cached = this.#locations.get(cacheKey);
    if (cached) return cached;

    const meta = this.getStatementMeta(statementId);
    const diag = meta[side];

    const pending = Promise.resolve()
      .then(() => this.#store.getLines(meta.unitId))
      .then((lines) => {
        if (diag.line > lines.length) {
          throw new DiagnosticMetadataError(
            `${statementId}/${side} 行号 ${diag.line} 超出单元 ${meta.unitId} 的行数 ${lines.length}`,
          );
        }
        const lineIndex = diag.line - 1;
        const line = lines[lineIndex];
        const lineCodePointLength = codePointCount(line);

        if (diag.column > lineCodePointLength) {
          throw new DiagnosticMetadataError(
            `${statementId}/${side} 起始列 ${diag.column} 超出第 ${diag.line} 行的码点长度 ${lineCodePointLength}`,
          );
        }
        if (diag.column + diag.length > lineCodePointLength) {
          throw new DiagnosticMetadataError(
            `${statementId}/${side} 高亮区间 [${diag.column}, ${diag.column + diag.length}) 超出该行长度`,
          );
        }

        const result = Object.freeze({
          statementId,
          side,
          unitId: meta.unitId,
          line: diag.line,
          lineIndex,
          column: diag.column,                 // 码点列
          utf16Index: codePointColumnToUtf16Index(line, diag.column),
          length: diag.length,                 // 码点长度
          snippet: sliceByCodePoints(line, diag.column, diag.column + diag.length),
          lineSnippet: line,                  // 仅当前行，不回传整份单元
        });
        this.#locations.set(cacheKey, result);
        return result;
      })
      .catch((err) => {
        this.#locations.delete(cacheKey); // 失败不缓存
        throw err;
      });

    this.#locations.set(cacheKey, pending);
    return pending;
  }

  // 连续定位左右两侧，便于 UI 切换；两侧结果独立、绝不合并。
  async locateBoth(statementId) {
    const [left, right] = await Promise.all([
      this.locate(statementId, 'left'),
      this.locate(statementId, 'right'),
    ]);
    return Object.freeze({ left, right });
  }

  clearCache() {
    this.#locations.clear();
  }
}
