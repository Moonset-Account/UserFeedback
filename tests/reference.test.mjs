// 独立参考预言机：用与 src/evaluator 不同的写法（手工取模/钳制）
// 重新实现 8/16/32 位算术策略，逐矩阵对照执行器的实际位串与错误码。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execute, litBits, op } from '../src/index.js';
import { mulberry32 } from './support.mjs';

const WIDTHS = [8, 16, 32];
const SIGNED = [false, true];
const POLICIES = ['wrap', 'error', 'saturate'];
const ARITH = ['add', 'sub', 'mul', 'div', 'mod', 'neg'];

function reference(opName, uA, uB, W, signed, overflow) {
  const mod = 1n << BigInt(W);
  const mask = mod - 1n;
  const signBit = 1n << BigInt(W - 1);
  const interpret = (u) => (signed && u >= signBit ? u - mod : u);
  const a = interpret(uA);
  const b = opName === 'neg' ? 0n : interpret(uB);

  if ((opName === 'div' || opName === 'mod') && b === 0n) {
    return { ok: false, code: 'DIV_BY_ZERO' };
  }

  let r;
  switch (opName) {
    case 'add': r = a + b; break;
    case 'sub': r = a - b; break;
    case 'mul': r = a * b; break;
    case 'div': r = a / b; break; // BigInt 向零截断，与题面约定一致
    case 'mod': r = a % b; break;
    case 'neg': r = -a; break;
    default: throw new Error(`ref unknown op ${opName}`);
  }

  const lo = signed ? -signBit : 0n;
  const hi = signed ? signBit - 1n : mask;
  if (r < lo || r > hi) {
    if (overflow === 'error') return { ok: false, code: 'OVERFLOW' };
    if (overflow === 'saturate') r = r < lo ? lo : hi;
  }
  const p = ((r % mod) + mod) % mod; // 手工无符号取模 -> 低 W 位
  return { ok: true, bits: p.toString(2).padStart(W, '0') };
}

function pattern(W, u) {
  return u.toString(2).padStart(W, '0');
}

test('独立参考预言机：算术 × 位宽 × 符号 × 溢出策略 × 边界/随机操作数', () => {
  const rng = mulberry32(424242);
  const mismatches = [];
  let checks = 0;

  for (const W of WIDTHS) {
    const maxU = (1n << BigInt(W)) - 1n;
    const half = 1n << BigInt(W - 1);
    const operands = [
      0n, 1n, maxU, half, half - 1n, half + 1n, 2n, (1n << BigInt(W - 2)),
    ];
    for (let k = 0; k < 6; k++) operands.push(BigInt(Math.floor(rng() * Number(maxU) + 1)));

    for (const signed of SIGNED) {
      for (const overflow of POLICIES) {
        for (const opName of ARITH) {
          const pairs = opName === 'neg' ? operands.map((u) => [u, 0n]) : operands.flatMap((uA) =>
            operands.slice(0, 10).map((uB) => [uA, uB]));
          for (const [uA, uB] of pairs) {
            const tree = op(
              opName,
              opName === 'neg'
                ? [litBits(pattern(W, uA), { width: W, signed })]
                : [litBits(pattern(W, uA), { width: W, signed }), litBits(pattern(W, uB), { width: W, signed })],
              { width: W, signed, overflow },
            );
            const actual = execute(tree, {});
            const expected = reference(opName, uA, uB, W, signed, overflow);
            checks++;
            if (expected.ok) {
              if (!actual.ok || actual.bits !== expected.bits) {
                mismatches.push({ W, signed, overflow, opName, uA: uA.toString(), uB: uB.toString(),
                  expected, actual: actual.ok ? actual.bits : actual.error.code });
              }
            } else {
              if (actual.ok || actual.error.code !== expected.code) {
                mismatches.push({ W, signed, overflow, opName, uA: uA.toString(), uB: uB.toString(),
                  expected, actual: actual.ok ? actual.bits : actual.error.code });
              }
            }
          }
        }
      }
    }
  }

  assert.equal(mismatches.length, 0, JSON.stringify(mismatches.slice(0, 5), null, 2));
  console.log(`[reference] 独立预言机矩阵完成 ${checks} 个算术用例，全部与执行器一致`);
});
