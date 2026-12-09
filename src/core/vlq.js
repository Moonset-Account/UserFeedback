// Base64 VLQ 编解码（Source Map v3 mappings 使用）。
// 纯函数、零依赖，可同时在 Node 与浏览器中运行。
// 规范要点：
//   - 每个 VLQ 由若干 6-bit 字符组成，字符最高位(0x20)为续位；
//   - 每组低 5 位按小端拼接；
//   - 最终整数的最低位是符号位，其余右移一位为绝对值。

const B64_ALPHABET =
  'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';

const CHAR_TO_DIGIT = new Map();
for (let i = 0; i < B64_ALPHABET.length; i += 1) {
  CHAR_TO_DIGIT.set(B64_ALPHABET[i], i);
}

const CONTINUATION_BIT = 0x20;
const PAYLOAD_MASK = 0x1f;

/**
 * 解码一个 VLQ 字符串为有符号整数数组（一个 mapping segment 的全部字段）。
 * @param {string} text
 * @returns {number[]}
 */
export function decodeVlq(text) {
  const values = [];
  let shift = 0;
  let accumulated = 0;

  for (const ch of text) {
    const digit = CHAR_TO_DIGIT.get(ch);
    if (digit === undefined) {
      throw new Error(`VLQ: 非法字符 ${JSON.stringify(ch)}`);
    }
    accumulated += (digit & PAYLOAD_MASK) << shift;

    if (digit & CONTINUATION_BIT) {
      shift += 5;
    } else {
      const negative = accumulated & 1;
      const magnitude = accumulated >> 1;
      values.push(negative ? -magnitude : magnitude);
      accumulated = 0;
      shift = 0;
    }
  }

  if (shift !== 0) {
    throw new Error(`VLQ: 字符串 ${JSON.stringify(text)} 以未结束的续位组结尾`);
  }
  return values;
}

/**
 * 把一个有符号整数编码为 VLQ 字符串。
 * @param {number} value
 * @returns {string}
 */
export function encodeVlq(value) {
  if (!Number.isInteger(value)) {
    throw new Error(`VLQ: 只能编码整数，收到 ${value}`);
  }
  let unsigned = value < 0 ? (-value << 1) | 1 : value << 1;
  let out = '';
  do {
    let digit = unsigned & PAYLOAD_MASK;
    unsigned >>= 5;
    if (unsigned > 0) {
      digit |= CONTINUATION_BIT;
    }
    out += B64_ALPHABET[digit];
  } while (unsigned > 0);
  return out;
}

/**
 * 把字段数组编码为一个 segment 字符串。
 * @param {number[]} fields
 * @returns {string}
 */
export function encodeSegment(fields) {
  return fields.map(encodeVlq).join('');
}

export { B64_ALPHABET };
