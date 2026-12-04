import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import {
  parseDecimal,
  formatFixed,
  roundRationalScaled,
  amountForSlice,
  allocatedQuantityForSlice,
} from '../src/index.mjs';

describe('精确十进制解析与格式化', () => {
  test('普通小数字符串保留精度', () => {
    assert.deepEqual(parseDecimal('12.50'), { coeff: 1250n, scale: 2 });
    assert.deepEqual(parseDecimal('100'), { coeff: 100n, scale: 0 });
    assert.deepEqual(parseDecimal('-3.25'), { coeff: -325n, scale: 2 });
    assert.deepEqual(parseDecimal('+0.001'), { coeff: 1n, scale: 3 });
  });

  test('指数写法归一化', () => {
    assert.deepEqual(parseDecimal('1e3'), { coeff: 1000n, scale: 0 });
    assert.deepEqual(parseDecimal('1.5e2'), { coeff: 150n, scale: 0 });
    assert.deepEqual(parseDecimal('1.5e-1'), { coeff: 15n, scale: 2 });
  });

  test('number 输入走 String 转换且拒绝 Infinity/NaN', () => {
    assert.deepEqual(parseDecimal(0.1), { coeff: 1n, scale: 1 });
    assert.throws(() => parseDecimal(Infinity), /有限/);
    assert.throws(() => parseDecimal(NaN), /有限/);
  });

  test('非法输入抛出明确错误', () => {
    assert.throws(() => parseDecimal(''), /不能为空/);
    assert.throws(() => parseDecimal('1.2.3'), /多个小数点/);
    assert.throws(() => parseDecimal('abc'), /合法十进制/);
    assert.throws(() => parseDecimal({}), /必须是/);
  });

  test('formatFixed 补零与整数', () => {
    assert.equal(formatFixed(0n, 2), '0.00');
    assert.equal(formatFixed(1234n, 2), '12.34');
    assert.equal(formatFixed(5n, 4), '0.0005');
    assert.equal(formatFixed(99999999999999n, 2), '999999999999.99');
    assert.equal(formatFixed(9999999999999900n, 2), '99999999999999.00');
    assert.equal(formatFixed(-1250n, 2), '-12.50');
    assert.throws(() => formatFixed(1n, -1), /decimals/);
  });
});

describe('有理数舍入', () => {
  test('halfUp 四舍五入', () => {
    // 1/3 保留 2 位 -> 0.33
    assert.equal(roundRationalScaled(1n, 3n, 2, 'halfUp'), 33n);
    // 2/3 -> 0.67
    assert.equal(roundRationalScaled(2n, 3n, 2, 'halfUp'), 67n);
    // 恰好 0.005（1/200 * 100 = 0.5）在 2 位小数半进位
    assert.equal(roundRationalScaled(1n, 200n, 2, 'halfUp'), 1n); // 0.005 -> 0.01 => scaled 1
  });

  test('halfEven 银行家舍入', () => {
    // 0.5 在整数位：1/2 -> 偶数 0
    assert.equal(roundRationalScaled(1n, 2n, 0, 'halfEven'), 0n);
    // 1.5 -> 偶数 2
    assert.equal(roundRationalScaled(3n, 2n, 0, 'halfEven'), 2n);
  });

  test('trunc 直接截断', () => {
    assert.equal(roundRationalScaled(2n, 3n, 2, 'trunc'), 66n);
  });

  test('分母非正或分子为负报错', () => {
    assert.throws(() => roundRationalScaled(1n, 0n, 2), /分母必须为正/);
    assert.throws(() => roundRationalScaled(-1n, 2n, 2), /非负/);
  });
});

describe('切片金额与用量分摊', () => {
  test('可整除分摊得到精确金额', () => {
    // 总量 3 单位 / 3 小时，切片 1 小时 => 分摊 1 单位；单价 12.50
    const r = amountForSlice({
      price: '12.50',
      quantity: '3',
      sliceDurationMs: 1 * 3600_000,
      totalDurationMs: 3 * 3600_000,
      moneyDecimals: 2,
    });
    assert.equal(r.amount, '12.50');
    assert.equal(r.numerator, 1250n * 3n * BigInt(3600_000));
    assert.equal(r.denominator, 100n * 1n * BigInt(3 * 3600_000));
  });

  test('除不尽时按配置精度舍入，且内部保持精确分数', () => {
    // 单价 0.01，总量 1，切片占 1/3：金额 = 0.01/3
    const r2 = amountForSlice({
      price: '0.01', quantity: '1',
      sliceDurationMs: 1, totalDurationMs: 3, moneyDecimals: 2,
    });
    assert.equal(r2.amount, '0.00'); // 0.00333... 保留两位四舍五入为 0.00
    const r4 = amountForSlice({
      price: '0.01', quantity: '1',
      sliceDurationMs: 1, totalDurationMs: 3, moneyDecimals: 4,
    });
    assert.equal(r4.amount, '0.0033');
    const r6 = amountForSlice({
      price: '0.01', quantity: '1',
      sliceDurationMs: 1, totalDurationMs: 3, moneyDecimals: 6,
    });
    assert.equal(r6.amount, '0.003333');
    // 精确分数未被舍入污染：1/300
    assert.equal(r6.numerator, 1n);
    assert.equal(r6.denominator, 300n);
  });

  test('大金额不丢精度（超过 Number 安全整数的中间运算也由 BigInt 承担）', () => {
    const r = amountForSlice({
      price: '999999999999.99',
      quantity: '100',
      sliceDurationMs: 1,
      totalDurationMs: 3,
      moneyDecimals: 2,
    });
    // 999999999999.99 * 100 / 3 = 33333333333333 恰好整除
    assert.equal(r.amount, '33333333333333.00');
  });

  test('分摊用量字符串', () => {
    assert.equal(
      allocatedQuantityForSlice({ quantity: '100', sliceDurationMs: 30, totalDurationMs: 100 }),
      '30.000000',
    );
    assert.equal(
      allocatedQuantityForSlice({
        quantity: '1', sliceDurationMs: 1, totalDurationMs: 3, quantityDecimals: 6,
      }),
      '0.333333',
    );
  });

  test('非法时长参数报错', () => {
    assert.throws(
      () => amountForSlice({ price: '1', quantity: '1', sliceDurationMs: 0, totalDurationMs: 10 }),
      /正整数/,
    );
    assert.throws(
      () => amountForSlice({ price: '1', quantity: '1', sliceDurationMs: 11, totalDurationMs: 10 }),
      /不能超过/,
    );
  });
});
