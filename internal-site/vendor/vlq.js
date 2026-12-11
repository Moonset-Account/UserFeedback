// 纯本地模块：Source Map Base64-VLQ 解码（不依赖任何外部库）。
// 规范参考 Source Map Revision 3：每个 VLQ 段的字段为
// [生成列增量, 源索引增量, 源行增量(0 基), 源列增量, 名称索引增量]。

const B64 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
const B64_INDEX = new Map(Array.from(B64, (ch, i) => [ch, i]));
const VLQ_BASE_SHIFT = 5;
const VLQ_BASE = 1 << VLQ_BASE_SHIFT; // 32
const VLQ_BASE_MASK = VLQ_BASE - 1; // 0x1F
const VLQ_CONTINUATION_BIT = VLQ_BASE; // 0x20
const VLQ_SIGN_BIT = 1;

/**
 * 解码单个 Base64-VLQ 有符号整数。
 * @param {string} str
 * @param {number} start 起始下标
 * @returns {{ value: number, next: number }}
 */
export function decodeVlq(str, start) {
  let result = 0;
  let shift = 0;
  let continuation = 1;
  let i = start;

  while (continuation) {
    if (i >= str.length) {
      throw new Error('VLQ 字符串在段中途结束');
    }
    const digit = B64_INDEX.get(str[i]);
    if (digit === undefined) {
      throw new Error(`非法 VLQ 字符: ${str[i]}`);
    }
    continuation = digit & VLQ_CONTINUATION_BIT;
    const chunk = digit & VLQ_BASE_MASK;
    result += chunk << shift;
    shift += VLQ_BASE_SHIFT;
    i += 1;
  }

  const negate = Boolean(result & VLQ_SIGN_BIT);
  // 规范顺序：先逻辑右移去掉符号位，再按符号取负（不能先取负再移位）。
  result = result >>> 1;
  return { value: negate ? -result : result, next: i };
}

/**
 * 把一整段（逗号分隔之前的字符串）解码成 1/4/5 个字段的整数数组。
 * @param {string} segment
 * @returns {number[]}
 */
export function decodeSegment(segment) {
  const fields = [];
  let i = 0;
  while (i < segment.length) {
    const r = decodeVlq(segment, i);
    fields.push(r.value);
    i = r.next;
  }
  if (fields.length !== 1 && fields.length !== 4 && fields.length !== 5) {
    throw new Error(`非法映射段，字段数=${fields.length}`);
  }
  return fields;
}
