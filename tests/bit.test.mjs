import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  bitsFromInt,
  bitsFromUnsigned,
  coerceBits,
  hexOfBits,
  signedFromBits,
  unsignedFromBits,
  valueToBits,
} from '../src/bit.js';

test('位串：无符号边界与二补码', () => {
  assert.equal(bitsFromInt(255, 8), '11111111');
  assert.equal(bitsFromInt(256, 8), '00000000'); // 低 8 位截断
  assert.equal(bitsFromInt(-1, 8), '11111111');
  assert.equal(bitsFromInt(-128, 8), '10000000');
  assert.equal(bitsFromInt(127, 8), '01111111');
  assert.equal(bitsFromInt(65535, 16), '1111111111111111');
  assert.equal(bitsFromInt(65536, 16), '0000000000000000');
  assert.equal(bitsFromInt(-1, 32), '1'.repeat(32));
  assert.equal(bitsFromInt(2 ** 32 - 1, 32), '1'.repeat(32));
  assert.equal(bitsFromUnsigned(0n, 1), '0');
  assert.equal(bitsFromUnsigned(1n, 1), '1');
});

test('位串：有符号解释', () => {
  assert.equal(signedFromBits('10000000', 8), -128n);
  assert.equal(signedFromBits('11111111', 8), -1n);
  assert.equal(signedFromBits('01111111', 8), 127n);
  assert.equal(signedFromBits('1000000000000000', 16), -32768n);
  assert.equal(signedFromBits('11111111111111111111111111111111', 32), -1n);
  assert.equal(unsignedFromBits('11111111'), 255n);
});

test('位宽转换按位搬运（零扩展/截断），不做符号扩展', () => {
  assert.equal(coerceBits('11111111', 8, 16), '0000000011111111');
  assert.equal(coerceBits('10000000', 8, 32), '00000000000000000000000010000000');
  assert.equal(coerceBits('1111111111111111', 16, 8), '11111111');
  assert.equal(coerceBits('1010', 4, 1), '0'); // 低 1 位
  assert.equal(coerceBits('1011', 4, 1), '1');
  assert.equal(coerceBits('0101', 4, 4), '0101');
});

test('十六进制视图', () => {
  assert.equal(hexOfBits('11111111'), '0xff');
  assert.equal(hexOfBits('10000000'), '0x80');
  assert.equal(hexOfBits('1'), '0x1');
  assert.equal(hexOfBits('11111111111111111111111111111111'), '0xffffffff');
});

test('外部输入值归一化', () => {
  assert.equal(valueToBits(255, 8), '11111111');
  assert.equal(valueToBits(-1, 8), '11111111');
  assert.equal(valueToBits(256, 8), '00000000');
  assert.equal(valueToBits('0xff', 8), '11111111');
  assert.equal(valueToBits('0b1010', 8), '00001010');
  assert.equal(valueToBits('123456', 16), bitsFromInt(123456, 16));
  assert.equal(valueToBits(42n, 8), '00101010');
  assert.equal(valueToBits({ bits: '101' }, 8), '00000101');
  assert.throws(() => valueToBits(1.5, 8), /整数/);
  assert.throws(() => valueToBits('not-a-number', 8), /无法解析/);
});
