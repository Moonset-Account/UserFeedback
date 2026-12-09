// 手写 UTF-8 序列工具：只依赖字节本身判定序列长度与完整字符边界。
// 题目保证流内容本身是合法 UTF-8，唯一的“不完整”只可能出现在连接关闭时的尾部。

/**
 * 返回某个 UTF-8 首字节对应的序列长度（1~4）；-1 表示非法首字节。
 */
export function seqLength(b0) {
  if (b0 < 0x80) return 1;                 // 0xxxxxxx
  if ((b0 & 0xe0) === 0xc0) return 2;      // 110xxxxx
  if ((b0 & 0xf0) === 0xe0) return 3;      // 1110xxxx
  if ((b0 & 0xf8) === 0xf0) return 4;      // 11110xxx
  return -1;
}

/**
 * 从字节数组起点解码“已经完整”的 UTF-8 字符。
 * 返回：
 *   text      本次解出的完整字符
 *   consumed  完整字符占用的字节数
 *   incomplete 末尾是否停在一个不完整序列上（连接未关时必须保留这些字节）
 *   invalid   是否遇到非法编码（合成数据不会出现，出现即抛错由上层处理）
 */
export function decodePrefix(bytes) {
  let i = 0;
  let text = '';
  while (i < bytes.length) {
    const b0 = bytes[i];
    const n = seqLength(b0);
    if (n === -1) {
      return { text, consumed: i, incomplete: false, invalid: true };
    }
    // 剩余字节不够组成该字符：连接未关，保留，不产生替换符
    if (i + n > bytes.length) {
      return { text, consumed: i, incomplete: true, invalid: false };
    }
    let cp = b0 & (n === 2 ? 0x1f : n === 3 ? 0x0f : 0x07);
    for (let k = 1; k < n; k++) {
      const b = bytes[i + k];
      if ((b & 0xc0) !== 0x80) {
        return { text, consumed: i, incomplete: false, invalid: true };
      }
      cp = (cp << 6) | (b & 0x3f);
    }
    // 拒绝 overlong、代理区、超 Unicode 范围的编码
    const overlong =
      (n === 2 && cp < 0x80) ||
      (n === 3 && cp < 0x800) ||
      (n === 4 && cp < 0x10000);
    const surrogate = cp >= 0xd800 && cp <= 0xdfff;
    if (overlong || surrogate || cp > 0x10ffff) {
      return { text, consumed: i, incomplete: false, invalid: true };
    }
    text += String.fromCodePoint(cp);
    i += n;
  }
  return { text, consumed: i, incomplete: false, invalid: false };
}

/**
 * 计算一段字节中“从起点开始的完整 UTF-8 序列”结束位置。
 * 参考实现（TextDecoder 路线）用它裁掉不完整尾，避免在连接未关时提前出替换符。
 */
export function completePrefixLength(bytes) {
  let i = 0;
  while (i < bytes.length) {
    const n = seqLength(bytes[i]);
    if (n === -1) return i;
    if (i + n > bytes.length) return i;
    for (let k = 1; k < n; k++) {
      if ((bytes[i + k] & 0xc0) !== 0x80) return i;
    }
    i += n;
  }
  return i;
}
