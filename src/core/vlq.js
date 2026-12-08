// VLQ (Variable-Length Quantity) Base64 编解码，Source Map v3 mappings 使用。
// 纯函数、无 DOM / Node 依赖，可同时在浏览器与 Node 测试中使用。

export const VLQ_B64 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';

const VLQ_INDEX = new Map();
for (let i = 0; i < VLQ_B64.length; i += 1) VLQ_INDEX.set(VLQ_B64[i], i);

const CONTINUATION_BIT = 0x20;
const VALUE_MASK = 0x1f;

/**
 * 将一个有符号整数编码为 VLQ Base64 字符串。
 * 编码规则：最低位为符号位，其余位左移 1 位；每 5 bit 一组，组间用 continuation 位连接。
 * @param {number} value
 * @returns {string}
 */
export function encodeVlq(value) {
  if (!Number.isInteger(value)) {
    throw new TypeError(`VLQ 只能编码整数，收到 ${String(value)}`);
  }
  let unsigned = value < 0 ? ((-value) << 1) | 1 : value << 1;
  let out = '';
  do {
    let digit = unsigned & VALUE_MASK;
    unsigned >>= 5;
    if (unsigned > 0) digit |= CONTINUATION_BIT;
    const ch = VLQ_B64[digit];
    if (ch === undefined) throw new Error(`VLQ 编码越界: ${value}`);
    out += ch;
  } while (unsigned > 0);
  return out;
}

/**
 * 从字符串指定位置解码一个 VLQ 值。
 * @param {string} text mappings 片段
 * @param {number} start 起始下标
 * @returns {{ value: number, pos: number }}
 */
export function decodeVlq(text, start) {
  if (typeof text !== 'string') throw new TypeError('decodeVlq 需要字符串');
  let pos = start;
  let result = 0;
  let shift = 0;
  let digit;
  do {
    if (pos >= text.length) {
      throw new Error('Source Map mappings 的 VLQ 序列意外结束');
    }
    const ch = text[pos];
    pos += 1;
    digit = VLQ_INDEX.get(ch);
    if (digit === undefined) {
      throw new Error(`Source Map mappings 含非法 Base64 VLQ 字符: ${JSON.stringify(ch)}`);
    }
    result |= (digit & VALUE_MASK) << shift;
    shift += 5;
    if (shift > 35) throw new Error('Source Map mappings 的 VLQ 序列过长');
  } while (digit & CONTINUATION_BIT);

  const negative = result & 1;
  let value = result >> 1;
  if (negative) value = -value;
  return { value, pos };
}

/** 将一段 mappings 字符串中的所有 VLQ 字段顺序解码（测试与工具用）。 */
export function decodeAllVlq(segment) {
  const fields = [];
  let pos = 0;
  while (pos < segment.length) {
    const r = decodeVlq(segment, pos);
    fields.push(r.value);
    pos = r.pos;
  }
  return fields;
}
