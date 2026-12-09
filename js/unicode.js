// unicode.js
// 列约定：所有诊断列号均为“码点列”（code-point column），
// 即每个 Unicode 码点占一列——包括补充平面（astral，码点 >= U+10000）字符，
// 这类字符在 JavaScript 字符串中占两个 UTF-16 码元。

export function isSupplementaryCodePoint(cp) {
  return cp >= 0x10000 && cp <= 0x10ffff;
}

// 按码点拆成数组；孤立代理项会作为单独元素保留，随后由校验函数拦截。
export function codePointsOf(text) {
  return Array.from(text);
}

export function codePointCount(text) {
  return Array.from(text).length;
}

function assertNonNegativeInt(value, name) {
  if (!Number.isInteger(value) || value < 0) {
    throw new RangeError(`${name} 必须是非负整数，实际为 ${String(value)}`);
  }
}

// 码点列 -> JavaScript 字符串下标（UTF-16 码元下标）。
export function codePointColumnToUtf16Index(line, column) {
  const cps = Array.from(line);
  assertNonNegativeInt(column, 'column');
  if (column > cps.length) {
    throw new RangeError(`column=${column} 超出该行码点长度 ${cps.length}`);
  }
  let index = 0;
  for (let i = 0; i < column; i += 1) {
    index += cps[i].length; // 补充平面字符 length === 2
  }
  return index;
}

// 按码点切片，保证不会把一个补充平面字符切成两个孤立代理项。
export function sliceByCodePoints(line, startColumn, endColumn) {
  const cps = Array.from(line);
  assertNonNegativeInt(startColumn, 'startColumn');
  assertNonNegativeInt(endColumn, 'endColumn');
  if (endColumn < startColumn) {
    throw new RangeError('endColumn 不能小于 startColumn');
  }
  if (endColumn > cps.length) {
    throw new RangeError(`endColumn=${endColumn} 超出该行码点长度 ${cps.length}`);
  }
  return cps.slice(startColumn, endColumn).join('');
}

// 返回第一个孤立代理项的 UTF-16 下标；格式良好时返回 -1。
export function findLoneSurrogate(text) {
  for (let i = 0; i < text.length; i += 1) {
    const unit = text.charCodeAt(i);
    if (unit >= 0xdc00 && unit <= 0xdfff) {
      return i; // 未配对的低代理项
    }
    if (unit >= 0xd800 && unit <= 0xdbff) {
      const next = text.charCodeAt(i + 1);
      if (!(next >= 0xdc00 && next <= 0xdfff)) {
        return i; // 未配对的高代理项
      }
      i += 1;
    }
  }
  return -1;
}

export function assertWellFormed(text) {
  const at = findLoneSurrogate(text);
  if (at >= 0) {
    throw new TypeError(`原始文本在 UTF-16 下标 ${at} 处存在孤立代理项，拒绝载入`);
  }
}
