// 精确十进制 / 有理数运算工具。
// 金额与用量全部用 BigInt 定点或分数计算，避免 Number 浮点误差；
// 对外只输出字符串（JSON 安全），审计用的精确分数以 { numerator, denominator } 给出。

/**
 * 把十进制输入解析为定点整数：value = coeff * 10^(-scale)。
 * 支持字符串（含指数写法、正负号）、有限 number、bigint。
 * @param {string|number|bigint} input
 * @param {string} [fieldName]
 * @returns {{ coeff: bigint, scale: number }}
 */
export function parseDecimal(input, fieldName = 'value') {
  if (typeof input === 'bigint') return { coeff: input, scale: 0 };
  if (typeof input === 'number') {
    if (!Number.isFinite(input)) {
      throw new Error(`${fieldName} 必须是有限十进制数，收到 ${String(input)}`);
    }
    input = String(input);
  }
  if (typeof input !== 'string') {
    throw new Error(`${fieldName} 必须是十进制字符串或数字，收到 ${typeof input}`);
  }

  let s = input.trim();
  if (s === '') throw new Error(`${fieldName} 不能为空字符串`);

  let sign = 1n;
  if (s[0] === '-') {
    sign = -1n;
    s = s.slice(1);
  } else if (s[0] === '+') {
    s = s.slice(1);
  }

  let exponent = 0;
  const expMatch = /[eE][+-]?\d+$/.exec(s);
  if (expMatch) {
    exponent = Number(expMatch[0].slice(1));
    s = s.slice(0, expMatch.index);
  }

  const dotCount = (s.match(/\./g) ?? []).length;
  if (dotCount > 1) throw new Error(`${fieldName} 含多个小数点：${input}`);

  const [intPartRaw = '', fracPart = ''] = s.split('.');
  const intPart = intPartRaw === '' ? '0' : intPartRaw;
  if (!/^\d+$/.test(intPart) || !/^\d*$/.test(fracPart)) {
    throw new Error(`${fieldName} 不是合法十进制数：${input}`);
  }

  const digits = intPart + fracPart;
  let coeff = BigInt(digits || '0') * sign;
  let scale = fracPart.length - exponent; // value = coeff * 10^-scale

  if (scale < 0) {
    coeff *= 10n ** BigInt(-scale);
    scale = 0;
  }
  return { coeff, scale };
}

/**
 * 把定点整数（coeff * 10^-decimals）格式化为固定小数字符串。
 * @param {bigint} scaled
 * @param {number} decimals
 * @returns {string}
 */
export function formatFixed(scaled, decimals) {
  if (!Number.isInteger(decimals) || decimals < 0) {
    throw new Error(`decimals 必须是非负整数，收到 ${decimals}`);
  }
  const negative = scaled < 0n;
  let digits = (negative ? -scaled : scaled).toString();
  if (decimals === 0) return (negative ? '-' : '') + digits;
  if (digits.length <= decimals) digits = digits.padStart(decimals + 1, '0');
  const intDigits = digits.slice(0, digits.length - decimals);
  const fracDigits = digits.slice(digits.length - decimals);
  return `${negative ? '-' : ''}${intDigits}.${fracDigits}`;
}

/**
 * 有理数 n/d 四舍五入到 10^-decimals，返回缩放后的整数 q（即 round(n/d * 10^decimals)）。
 * 仅用于非负有理数。
 * @param {bigint} numerator
 * @param {bigint} denominator 正整数
 * @param {number} decimals
 * @param {'halfUp'|'halfEven'|'trunc'} [rounding]
 * @returns {bigint}
 */
export function roundRationalScaled(numerator, denominator, decimals, rounding = 'halfUp') {
  if (denominator <= 0n) throw new Error('有理数分母必须为正');
  if (numerator < 0n) throw new Error('本算子的金额/用量均为非负值');
  const factor = 10n ** BigInt(decimals);
  const scaled = numerator * factor;
  const quotient = scaled / denominator;
  const remainder = scaled % denominator;

  if (rounding === 'trunc') return quotient;
  if (rounding === 'halfEven') {
    const twice = 2n * remainder;
    if (twice > denominator) return quotient + 1n;
    if (twice === denominator) return quotient % 2n === 0n ? quotient : quotient + 1n;
    return quotient;
  }
  // halfUp（默认，计费常用四舍五入；非负数下等价于常见的“四舍五入”）
  return 2n * remainder >= denominator ? quotient + 1n : quotient;
}

/**
 * 计算单个切片的精确金额。
 *
 * 用量总量 quantity 定义为整条用量区间 [usageStart, usageEnd) 内的消耗总量，
 * 在切片 [sliceStart, sliceEnd) 上按时长比例分摊（用量强度在区间内恒定）：
 *   sliceQuantity = quantity * sliceDurationMs / totalDurationMs
 *   amount        = price * sliceQuantity
 *
 * 内部以 BigInt 分数精确计算，再按 moneyDecimals 舍入输出。
 *
 * @param {object} args
 * @param {string|number|bigint} args.price            单价（每用量单位）
 * @param {string|number|bigint} args.quantity         整条用量的总量
 * @param {number} args.sliceDurationMs                切片时长（毫秒，整数）
 * @param {number} args.totalDurationMs                整条用量时长（毫秒，整数）
 * @param {number} [args.moneyDecimals=2]
 * @param {'halfUp'|'halfEven'|'trunc'} [args.rounding='halfUp']
 * @returns {{ amount: string, amountScaled: bigint, numerator: bigint, denominator: bigint }}
 */
export function amountForSlice({
  price,
  quantity,
  sliceDurationMs,
  totalDurationMs,
  moneyDecimals = 2,
  rounding = 'halfUp',
}) {
  if (!Number.isInteger(sliceDurationMs) || sliceDurationMs <= 0) {
    throw new Error('sliceDurationMs 必须是正整数');
  }
  if (!Number.isInteger(totalDurationMs) || totalDurationMs <= 0) {
    throw new Error('totalDurationMs 必须是正整数');
  }
  if (sliceDurationMs > totalDurationMs) {
    throw new Error('切片时长不能超过整条用量时长');
  }
  const p = parseDecimal(price, 'price');
  const q = parseDecimal(quantity, 'quantity');
  if (p.coeff < 0n || q.coeff < 0n) throw new Error('单价与用量不能为负');

  // amount = (p.coeff/10^p.scale) * (q.coeff/10^q.scale) * d / D
  const numerator = p.coeff * q.coeff * BigInt(sliceDurationMs);
  const denominator = 10n ** BigInt(p.scale + q.scale) * BigInt(totalDurationMs);
  const amountScaled = roundRationalScaled(numerator, denominator, moneyDecimals, rounding);
  return {
    amount: formatFixed(amountScaled, moneyDecimals),
    amountScaled,
    numerator,
    denominator,
  };
}

/**
 * 计算切片分摊到的用量（按 duration 比例），按 quantityDecimals 舍入为字符串。
 * @returns {string}
 */
export function allocatedQuantityForSlice({
  quantity,
  sliceDurationMs,
  totalDurationMs,
  quantityDecimals = 6,
  rounding = 'halfUp',
}) {
  const q = parseDecimal(quantity, 'quantity');
  const numerator = q.coeff * BigInt(sliceDurationMs);
  const denominator = 10n ** BigInt(q.scale) * BigInt(totalDurationMs);
  const scaled = roundRationalScaled(numerator, denominator, quantityDecimals, rounding);
  return formatFixed(scaled, quantityDecimals);
}

/** 把任意时间输入归一化为 epoch 毫秒数（number）。 */
export function toEpochMs(value, fieldName = 'time') {
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) throw new Error(`${fieldName} 必须是有限时间戳（epoch 毫秒）`);
    return value;
  }
  if (value instanceof Date) {
    const t = value.getTime();
    if (Number.isNaN(t)) throw new Error(`${fieldName} 是无效 Date`);
    return t;
  }
  if (typeof value === 'string') {
    const t = Date.parse(value);
    if (Number.isNaN(t)) throw new Error(`${fieldName} 无法解析为时间：${value}`);
    return t;
  }
  throw new Error(`${fieldName} 必须是 epoch 毫秒数、ISO 时间字符串或 Date，收到 ${typeof value}`);
}

/** epoch 毫秒 -> ISO 字符串（用于展示）。 */
export function toIso(ms) {
  return new Date(ms).toISOString();
}
