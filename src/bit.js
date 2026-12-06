// 固定宽度位串（bit string）工具。
// 运行时所有值都表示为长度恰为 width 的 0/1 字符串（MSB 在前），
// 这正是题面要求保留的“返回位串”。算术内部使用 BigInt 做精确计算，
// 再按节点声明的位宽与策略落回位串。

export const INTEGER_WIDTHS = Object.freeze([8, 16, 32]);
export const BOOL_WIDTH = 1;

export function isIntegerWidth(w) {
  return w === 8 || w === 16 || w === 32;
}

export function maskForWidth(width) {
  return (1n << BigInt(width)) - 1n;
}

/** 把任意 BigInt 截断/回绕为 width 位无符号位模式（低 width 位，补码语义）。 */
export function asUintN(value, width) {
  return BigInt.asUintN(width, BigInt(value));
}

export function bitsFromUnsigned(u, width) {
  return u.toString(2).padStart(width, '0');
}

/** 任意整数 -> 指定宽度的位串（按低 width 位截断，负数得到二补码位模式）。 */
export function bitsFromInt(value, width) {
  return bitsFromUnsigned(asUintN(value, width), width);
}

export function unsignedFromBits(bits) {
  return BigInt('0b' + bits);
}

/** 把 width 位位串按有符号二补码解释为 BigInt。 */
export function signedFromBits(bits, width) {
  const u = unsignedFromBits(bits);
  const signBit = 1n << BigInt(width - 1);
  const modulus = 1n << BigInt(width);
  return u >= signBit ? u - modulus : u;
}

/**
 * 位模式宽度转换（按位搬运，不做符号扩展）：
 * - 源宽 == 目标宽：原样；
 * - 源宽 < 目标宽：高位补 0（零扩展）；
 * - 源宽 > 目标宽：保留最低目标宽位。
 */
export function coerceBits(bits, fromWidth, toWidth) {
  if (fromWidth === toWidth) return bits;
  if (toWidth > fromWidth) return bits.padStart(toWidth, '0');
  return bits.slice(bits.length - toWidth);
}

export function hexOfBits(bits) {
  const u = unsignedFromBits(bits);
  const hexDigits = Math.max(1, Math.ceil(bits.length / 4));
  return '0x' + u.toString(16).padStart(hexDigits, '0');
}

export function isTruthyBits(bits) {
  for (let i = 0; i < bits.length; i++) {
    if (bits[i] === '1') return true;
  }
  return false;
}

/** 校验并规范化用户直接给出的二进制位串。 */
export function normalizeBitString(bits, width, { allowLongerTruncate = false } = {}) {
  if (typeof bits !== 'string' || !/^[01]+$/.test(bits)) {
    throw new Error(`位串必须是仅含 0/1 的字符串，收到 ${JSON.stringify(bits)}`);
  }
  if (bits.length === width) return bits;
  if (bits.length < width) return bits.padStart(width, '0');
  if (allowLongerTruncate) return bits.slice(bits.length - width);
  throw new Error(`位串长度 ${bits.length} 超过节点宽度 ${width}`);
}

/**
 * 把外部输入值规范化为 width 位位串。
 * 支持 number / bigint / 字符串（0x 十六进制、0b 二进制、普通十进制）/
 * { bits } 位串对象。超宽值按低 width 位截断（与固定宽度硬件语义一致）。
 */
export function valueToBits(raw, width, radix = 'auto') {
  if (raw === null || raw === undefined) {
    throw new Error('输入值为空');
  }
  if (typeof raw === 'bigint') return bitsFromInt(raw, width);
  if (typeof raw === 'number') {
    if (!Number.isFinite(raw) || !Number.isInteger(raw)) {
      throw new Error(`输入数值必须是整数，收到 ${raw}`);
    }
    return bitsFromInt(BigInt(raw), width);
  }
  if (typeof raw === 'string') {
    const s = raw.trim();
    let value;
    if (radix === 'bin') {
      if (!/^[01]+$/.test(s)) throw new Error(`非法二进制输入 ${JSON.stringify(raw)}`);
      value = BigInt('0b' + s);
    } else if (radix === 'hex') {
      if (!/^0x[0-9a-fA-F]+$/.test(s) && !/^[0-9a-fA-F]+$/.test(s)) {
        throw new Error(`非法十六进制输入 ${JSON.stringify(raw)}`);
      }
      value = BigInt(s.startsWith('0x') || s.startsWith('0X') ? s : '0x' + s);
    } else if (radix === 'dec') {
      if (!/^-?\d+$/.test(s)) throw new Error(`非法十进制输入 ${JSON.stringify(raw)}`);
      value = BigInt(s);
    } else if (/^0x[0-9a-fA-F]+$/.test(s)) {
      value = BigInt(s);
    } else if (/^0b[01]+$/.test(s)) {
      value = BigInt(s);
    } else if (/^-?\d+$/.test(s)) {
      value = BigInt(s);
    } else {
      throw new Error(`无法解析的整数输入 ${JSON.stringify(raw)}`);
    }
    return bitsFromInt(value, width);
  }
  if (typeof raw === 'object' && typeof raw.bits === 'string') {
    return normalizeBitString(raw.bits, width, { allowLongerTruncate: true });
  }
  throw new Error(`不支持的输入值类型 ${typeof raw}`);
}

/** 生成运行时值描述（同时给出位串、十六进制与有/无符号整数视图）。 */
export function describeBV(bv) {
  const u = unsignedFromBits(bv.bits);
  const s = bv.signed ? signedFromBits(bv.bits, bv.width) : u;
  return {
    width: bv.width,
    bits: bv.bits,
    signed: Boolean(bv.signed),
    hex: hexOfBits(bv.bits),
    unsigned: Number(u),
    signedValue: Number(s),
  };
}
