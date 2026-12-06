import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  evaluate,
  execute,
  inputNode,
  ite,
  lit,
  logic,
  op,
  seq,
  errorNode,
  ExprError,
} from '../src/index.js';

const run = (tree, inputs = {}) => execute(tree, inputs);

test('8/16/32 位无符号回绕边界', () => {
  let r = run(op('add', [lit(255, { width: 8 }), lit(1, { width: 8 })], { width: 8, signed: false }));
  assert.equal(r.ok, true);
  assert.equal(r.bits, '00000000');
  assert.equal(r.unsigned, 0);

  r = run(op('add', [lit(65535, { width: 16 }), lit(1, { width: 16 })], { width: 16 }));
  assert.equal(r.bits, '0000000000000000');

  r = run(op('mul', [lit(200, { width: 8 }), lit(200, { width: 8 })], { width: 8 }));
  assert.equal(r.bits, '01000000'); // 40000 mod 256 = 64

  r = run(op('add', [lit(4294967295, { width: 32 }), lit(1, { width: 32 })], { width: 32 }));
  assert.equal(r.bits, '0'.repeat(32));

  r = run(op('sub', [lit(0, { width: 8 }), lit(1, { width: 8 })], { width: 8, signed: false }));
  assert.equal(r.bits, '11111111'); // 无符号下 0-1 回绕为 255
  assert.equal(r.unsigned, 255);
});

test('有符号 8/16/32 解释与回绕', () => {
  let r = run(op('add', [lit(127, { width: 8, signed: true }), lit(1, { width: 8, signed: true })], { width: 8, signed: true }));
  assert.equal(r.bits, '10000000');
  assert.equal(r.signedValue, -128);

  r = run(op('sub', [lit(-128, { width: 8, signed: true }), lit(1, { width: 8, signed: true })], { width: 8, signed: true }));
  assert.equal(r.bits, '01111111'); // -128-1 回绕为 127
  assert.equal(r.signedValue, 127);

  r = run(op('add', [lit(32767, { width: 16, signed: true }), lit(1, { width: 16, signed: true })], { width: 16, signed: true }));
  assert.equal(r.bits, '1000000000000000');
  assert.equal(r.signedValue, -32768);

  r = run(op('neg', [lit(-2147483648, { width: 32, signed: true })], { width: 32, signed: true, overflow: 'wrap' }));
  assert.equal(r.bits, '10000000000000000000000000000000'); // 回绕：MIN 取负仍是 MIN 位模式
  assert.equal(r.signedValue, -2147483648);
});

test('overflow=error：越界产生第一个可观察 OVERFLOW 错误', () => {
  const tree = op('add', [lit(127, { width: 8, signed: true }), lit(1, { width: 8, signed: true })],
    { width: 8, signed: true, overflow: 'error' });
  const out = run(tree);
  assert.equal(out.ok, false);
  assert.equal(out.error.code, 'OVERFLOW');
  assert.equal(out.error.path, 'root');
  assert.equal(out.error.op, 'add');
  assert.equal(out.error.details.result, '128');

  assert.throws(() => evaluate(tree), (e) => e instanceof ExprError && e.code === 'OVERFLOW');

  // 无符号越界同样报错
  const u = run(op('add', [lit(255, { width: 8 }), lit(1, { width: 8 })], { width: 8, signed: false, overflow: 'error' }));
  assert.equal(u.error.code, 'OVERFLOW');

  // 范围内不报错
  const ok = run(op('add', [lit(126, { width: 8, signed: true }), lit(1, { width: 8, signed: true })],
    { width: 8, signed: true, overflow: 'error' }));
  assert.equal(ok.ok, true);
  assert.equal(ok.bits, '01111111');
});

test('overflow=saturate：钳到表示域极值', () => {
  let r = run(op('add', [lit(127, { width: 8, signed: true }), lit(10, { width: 8, signed: true })],
    { width: 8, signed: true, overflow: 'saturate' }));
  assert.equal(r.bits, '01111111');
  assert.equal(r.signedValue, 127);

  r = run(op('sub', [lit(-128, { width: 8, signed: true }), lit(10, { width: 8, signed: true })],
    { width: 8, signed: true, overflow: 'saturate' }));
  assert.equal(r.bits, '10000000');
  assert.equal(r.signedValue, -128);

  r = run(op('add', [lit(255, { width: 8 }), lit(5, { width: 8 })], { width: 8, signed: false, overflow: 'saturate' }));
  assert.equal(r.bits, '11111111');
});

test('除法：向零截断、除零错误、INT_MIN/-1 边界与策略', () => {
  let r = run(op('div', [lit(-7, { width: 8, signed: true }), lit(2, { width: 8, signed: true })], { width: 8, signed: true }));
  assert.equal(r.signedValue, -3); // BigInt 除法向零截断

  r = run(op('mod', [lit(-7, { width: 8, signed: true }), lit(2, { width: 8, signed: true })], { width: 8, signed: true }));
  assert.equal(r.signedValue, -1); // 余数随被除数符号

  const z = run(op('div', [lit(1, { width: 8 }), lit(0, { width: 8 })], { width: 8 }));
  assert.equal(z.ok, false);
  assert.equal(z.error.code, 'DIV_BY_ZERO');
  assert.equal(z.error.path, 'root');

  const mz = run(op('mod', [lit(1, { width: 8 }), lit(0, { width: 8 })], { width: 8 }));
  assert.equal(mz.error.code, 'DIV_BY_ZERO');

  // INT8_MIN / -1
  const minOver = op('div', [lit(-128, { width: 8, signed: true }), lit(-1, { width: 8, signed: true })],
    { width: 8, signed: true, overflow: 'wrap' });
  r = run(minOver);
  assert.equal(r.bits, '10000000'); // 128 回绕为 -128 位模式

  const minErr = run(op('div', [lit(-128, { width: 8, signed: true }), lit(-1, { width: 8, signed: true })],
    { width: 8, signed: true, overflow: 'error' }));
  assert.equal(minErr.error.code, 'OVERFLOW');

  const minSat = run(op('div', [lit(-128, { width: 8, signed: true }), lit(-1, { width: 8, signed: true })],
    { width: 8, signed: true, overflow: 'saturate' }));
  assert.equal(minSat.signedValue, 127);
});

test('位运算与移位边界', () => {
  assert.equal(run(op('band', [lit(0xf0, { width: 8 }), lit(0x0f, { width: 8 })], { width: 8 })).bits, '00000000');
  assert.equal(run(op('bor', [lit(0xf0, { width: 8 }), lit(0x0f, { width: 8 })], { width: 8 })).bits, '11111111');
  assert.equal(run(op('bxor', [lit(0xff, { width: 8 }), lit(0x0f, { width: 8 })], { width: 8 })).bits, '11110000');
  assert.equal(run(op('bnot', [lit(0x00, { width: 8 })], { width: 8 })).bits, '11111111');

  let r = run(op('shl', [lit(1, { width: 8 }), lit(7, { width: 8 })], { width: 8 }));
  assert.equal(r.bits, '10000000');
  r = run(op('shl', [lit(1, { width: 8 }), lit(8, { width: 8 })], { width: 8 }));
  assert.equal(r.bits, '00000000'); // 移位量 >= 位宽
  r = run(op('shr', [lit(0x80, { width: 8 }), lit(1, { width: 8 })], { width: 8, signed: false }));
  assert.equal(r.bits, '01000000'); // 逻辑右移
  r = run(op('shr', [lit(0x80, { width: 8, signed: true }), lit(1, { width: 8, signed: true })], { width: 8, signed: true }));
  assert.equal(r.bits, '11000000'); // 算术右移：-128 >> 1 = -64
});

test('比较按节点符号域解释，结果为 1 位位串', () => {
  const signedLt = run(op('lt', [lit(-1, { width: 8, signed: true }), lit(0, { width: 8, signed: true })], { width: 8, signed: true }));
  assert.equal(signedLt.bits, '1');
  const unsignedLt = run(op('lt', [lit(255, { width: 8 }), lit(0, { width: 8 })], { width: 8, signed: false }));
  assert.equal(unsignedLt.bits, '0');
  const unsignedGt = run(op('gt', [lit(255, { width: 8 }), lit(1, { width: 8 })], { width: 8 }));
  assert.equal(unsignedGt.bits, '1');
  assert.equal(run(op('eq', [lit(1, { width: 16 }), lit(1, { width: 8 })], { width: 16 })).bits, '1'); // 宽度强制后相等
  assert.equal(run(op('ne', [lit(1, { width: 8 }), lit(2, { width: 8 })], { width: 8 })).bits, '1');
});

test('输入节点记录读取次序（含重复与嵌套）', () => {
  const tree = op('add', [
    inputNode('a', { width: 8 }),
    op('mul', [inputNode('b', { width: 8 }), inputNode('a', { width: 8 })], { width: 8 }),
  ], { width: 8 });
  const out = run(tree, { a: 3, b: 5 });
  assert.equal(out.ok, true);
  assert.deepEqual(out.reads.map((r) => r.name), ['a', 'b', 'a']);
  assert.equal(out.bits, bitsOf(3 + 5 * 3, 8));

  // 同一名字的不同输入节点各自记录
  const two = op('add', [inputNode('x'), inputNode('x')], { width: 32 });
  assert.deepEqual(run(two, { x: 1 }).reads.map((r) => r.name), ['x', 'x']);
});

function bitsOf(n, w) {
  return (BigInt.asUintN(w, BigInt(n))).toString(2).padStart(w, '0');
}

test('缺失/非法输入是可观察错误，且已发生的读取保留在 trace 中', () => {
  const tree = op('add', [inputNode('a', { width: 8 }), inputNode('b', { width: 8 })], { width: 8 });
  const out = run(tree, { a: 1 });
  assert.equal(out.ok, false);
  assert.equal(out.error.code, 'INPUT_MISSING');
  assert.deepEqual(out.reads.map((r) => r.name), ['a']); // b 尚未求值

  const bad = run(inputNode('a', { width: 8 }), { a: 'nope' });
  assert.equal(bad.error.code, 'INPUT_INVALID');
  assert.equal(bad.reads.length, 0); // 读取未成功完成，不进入次序

  // 前一个输入成功读取、后一个输入非法：trace 只含已完成的 'a'
  const mixed = run(op('add', [inputNode('a', { width: 8 }), inputNode('b', { width: 8 })], { width: 8 }),
    { a: 1, b: 'bad' });
  assert.equal(mixed.error.code, 'INPUT_INVALID');
  assert.deepEqual(mixed.reads.map((r) => r.name), ['a']);

  // 输入函数式 source
  const fn = run(inputNode('a', { width: 8 }), (name) => (name === 'a' ? 42 : undefined));
  assert.equal(fn.bits, '00101010');
});

test('ite 短路：只求值条件与被选分支', () => {
  const risky = op('div', [lit(1, { width: 8 }), lit(0, { width: 8 })], { width: 8 });
  const treeTrue = ite(boolTrue(), lit(7, { width: 8 }), risky);
  const outT = run(treeTrue);
  assert.equal(outT.ok, true);
  assert.equal(outT.bits, '00000111'); // else 中的除零未被求值

  const treeFalse = ite(boolFalse(), risky, lit(9, { width: 8 }));
  const outF = run(treeFalse);
  assert.equal(outF.ok, true);
  assert.equal(outF.bits, '00001001'); // then 中的除零未被求值

  // 条件中的读取一定发生；未选分支中的读取不发生
  const tree = ite(
    op('gt', [inputNode('c', { width: 8 }), lit(0, { width: 8 })], { width: 8 }),
    inputNode('taken', { width: 8 }),
    inputNode('untaken', { width: 8 }),
  );
  const out = run(tree, { c: 1, taken: 11, untaken: 22 });
  assert.deepEqual(out.reads.map((r) => r.name), ['c', 'taken']);
  assert.equal(out.bits, '00001011');
  const out2 = run(tree, { c: 0, taken: 11, untaken: 22 });
  assert.deepEqual(out2.reads.map((r) => r.name), ['c', 'untaken']);
  assert.equal(out2.bits, '00010110');
});

function boolTrue() { return { kind: 'lit', width: 1, signed: false, bits: '1' }; }
function boolFalse() { return { kind: 'lit', width: 1, signed: false, bits: '0' }; }

test('logic and/or 短路读取次序', () => {
  const treeAnd = logic('and', inputNode('a'), inputNode('b'));
  assert.deepEqual(run(treeAnd, { a: 0, b: 1 }).reads.map((r) => r.name), ['a']);
  assert.equal(run(treeAnd, { a: 0, b: 1 }).bits, '0');
  assert.deepEqual(run(treeAnd, { a: 1, b: 0 }).reads.map((r) => r.name), ['a', 'b']);
  assert.equal(run(treeAnd, { a: 1, b: 1 }).bits, '1');

  const treeOr = logic('or', inputNode('a'), inputNode('b'));
  assert.deepEqual(run(treeOr, { a: 1, b: 0 }).reads.map((r) => r.name), ['a']);
  assert.equal(run(treeOr, { a: 1, b: 0 }).bits, '1');
  assert.deepEqual(run(treeOr, { a: 0, b: 1 }).reads.map((r) => r.name), ['a', 'b']);
  assert.equal(run(treeOr, { a: 0, b: 0 }).bits, '0');

  // 右侧除零在短路时不触发
  const orShort = logic('or', boolTrue(), op('div', [lit(1), lit(0)], { width: 32 }));
  assert.equal(run(orShort).ok, true);
});

test('seq 按序执行前置步骤并传播首个错误', () => {
  const tree = seq(
    [inputNode('a', { width: 8 }), op('div', [lit(1), lit(0)], { width: 8 })],
    lit(42, { width: 8 }),
  );
  const out = run(tree, { a: 5 });
  assert.equal(out.ok, false);
  assert.equal(out.error.code, 'DIV_BY_ZERO');
  assert.deepEqual(out.reads.map((r) => r.name), ['a']);

  const okSeq = seq([inputNode('a', { width: 8 })], lit(7, { width: 8 }));
  const ok = run(okSeq, { a: 1 });
  assert.equal(ok.ok, true);
  assert.equal(ok.bits, '00000111');
  assert.deepEqual(ok.reads.map((r) => r.name), ['a']);
});

test('error 节点被求值时抛出对应错误', () => {
  const tree = errorNode('DIV_BY_ZERO', 'folded', { originPath: 'root.args[1]' });
  const out = run(tree);
  assert.equal(out.ok, false);
  assert.equal(out.error.code, 'DIV_BY_ZERO');
  assert.equal(out.error.details.originPath, 'root.args[1]');
});

test('非法树在执行前被拒绝（TreeError）', () => {
  assert.throws(() => execute({ kind: 'nope' }), /未知节点/);
  assert.throws(() => execute(op('add', [lit(1), lit(2)], { width: 7 })), /位宽/);
  assert.throws(
    () => execute({ kind: 'op', op: 'add', width: 8, signed: false, trunc: 'low', overflow: 'wrap', args: [lit(1)] }),
    /需要 2 个/,
  );
});
