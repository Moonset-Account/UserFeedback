import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  compareTrees,
  differentialSweep,
  execute,
  inputNode,
  ite,
  lit,
  op,
  optimize,
  seq,
} from '../src/index.js';

test('题面核心：两个分支同为常量时，条件中的读取必须保留（结构与行为双重断言）', () => {
  // if (signed8(a) > 0) 1 else 1 —— 朴素折叠成常量 1 会丢掉对 a 的读取。
  const condition = op('gt', [inputNode('a', { width: 8, signed: true }), lit(0, { width: 8, signed: true })],
    { width: 8, signed: true });
  const tree = ite(condition, lit(1, { width: 8 }), lit(1, { width: 8 }));

  const { tree: opt, report } = optimize(tree);

  // 结构断言：优化树不是裸常量，而是 seq(条件, 共享常量)
  assert.equal(opt.kind, 'seq');
  assert.equal(opt.body.kind, 'lit');
  assert.equal(opt.body.bits, '00000001');
  assert.equal(opt.steps.length, 1);
  assert.equal(opt.steps[0].kind, 'op');
  assert.equal(opt.steps[0].op, 'gt');
  assert.equal(opt.steps[0].args[0].name, 'a');
  assert.ok(opt.origin[0].note.includes('equal-branches'));
  assert.ok(report.entries.some((e) => e.action === 'preserve-equal-branches' && e.path === 'root'));

  // 行为对照：覆盖真/假/边界输入，位串、错误、读取次序三者一致
  for (const a of [-128, -1, 0, 1, 127]) {
    const cmp = compareTrees(tree, opt, { a });
    assert.equal(cmp.match, true, `a=${a}: ${JSON.stringify(cmp.differences)}`);
    assert.equal(cmp.bitsEqual, true);
    assert.deepEqual(cmp.original.reads.map((r) => r.name), ['a']);
    assert.deepEqual(cmp.optimized.reads.map((r) => r.name), ['a']);
    assert.equal(cmp.optimized.bits, '00000001');
  }

  // 直接执行优化树也能观察到读取记录
  const out = execute(opt, { a: -5 });
  assert.equal(out.ok, true);
  assert.deepEqual(out.reads.map((r) => r.name), ['a']);
});

test('分支是不同表达式但折叠为同一常量：同样保留条件读取', () => {
  const condition = op('eq', [inputNode('flag', { width: 8 }), lit(1, { width: 8 })], { width: 8 });
  const tree = ite(
    condition,
    op('add', [lit(1, { width: 8 }), lit(1, { width: 8 })], { width: 8 }), // -> 2
    op('mul', [lit(2, { width: 8 }), lit(1, { width: 8 })], { width: 8 }), // -> 2
  );
  const { tree: opt } = optimize(tree);
  assert.equal(opt.kind, 'seq');
  assert.equal(opt.body.kind, 'lit');
  assert.equal(opt.body.bits, '00000010');
  assert.equal(opt.steps[0].args[0].name, 'flag');

  for (const flag of [0, 1, 255]) {
    const cmp = compareTrees(tree, opt, { flag });
    assert.equal(cmp.match, true, `flag=${flag}: ${JSON.stringify(cmp.differences)}`);
    assert.deepEqual(cmp.optimized.reads.map((r) => r.name), ['flag']);
  }
});

test('条件含多个读取：次序按条件内从左到右保留', () => {
  // (a + b) != 0 ? 42 : 42
  const condition = op('ne', [
    op('add', [inputNode('a', { width: 16 }), inputNode('b', { width: 16 })], { width: 16 }),
    lit(0, { width: 16 }),
  ], { width: 16 });
  const tree = ite(condition, lit(42, { width: 16 }), lit(42, { width: 16 }));
  const { tree: opt } = optimize(tree);
  assert.equal(opt.kind, 'seq');

  const cases = [
    { a: 0, b: 0 },
    { a: 1, b: 2 },
    { a: 65535, b: 1 }, // 回绕为 0
    { a: -1, b: 1 },
  ];
  for (const inputs of cases) {
    const cmp = compareTrees(tree, opt, inputs);
    assert.equal(cmp.match, true, JSON.stringify(cmp.differences));
    assert.deepEqual(cmp.original.reads.map((r) => r.name), ['a', 'b']);
    assert.deepEqual(cmp.optimized.reads.map((r) => r.name), ['a', 'b']);
    assert.equal(cmp.optimized.bits, lit(42, { width: 16 }).bits);
  }
});

test('两个分支化简为同一棵含读取的子树：条件读取在前、分支读取在后', () => {
  const cond = op('gt', [inputNode('c', { width: 8 }), lit(0, { width: 8 })], { width: 8 });
  const makeBranch = () => op('add', [inputNode('x', { width: 8 }), lit(0, { width: 8 })], { width: 8 });
  const tree = ite(cond, makeBranch(), makeBranch());

  const { tree: opt } = optimize(tree);
  assert.equal(opt.kind, 'seq');
  // seq 步骤是条件；body 是化简后的分支（add(x,0) -> x，可能带 convert 不需要因为同宽）
  assert.equal(opt.steps[0].args[0].name, 'c');
  assert.equal(opt.body.kind, 'input');
  assert.equal(opt.body.name, 'x');

  for (const [c, x] of [[0, 10], [1, 200], [-1, 255], [127, 1]]) {
    const cmp = compareTrees(tree, opt, { c, x });
    assert.equal(cmp.match, true, `c=${c},x=${x}: ${JSON.stringify(cmp.differences)}`);
    assert.deepEqual(cmp.optimized.reads.map((r) => r.name), ['c', 'x']);
    assert.equal(cmp.optimized.bits, (BigInt.asUintN(8, BigInt(x))).toString(2).padStart(8, '0'));
  }
});

test('交错嵌套条件：未化简的 ite 保持短路与多层读取次序', () => {
  // outer: if a>0 then (if b>0 then c else d) else e
  const inner = ite(
    op('gt', [inputNode('b', { width: 8, signed: true }), lit(0, { width: 8, signed: true })], { width: 8, signed: true }),
    inputNode('c', { width: 8 }),
    inputNode('d', { width: 8 }),
  );
  const tree = ite(
    op('gt', [inputNode('a', { width: 8, signed: true }), lit(0, { width: 8, signed: true })], { width: 8, signed: true }),
    inner,
    inputNode('e', { width: 8 }),
  );
  const { tree: opt, report } = optimize(tree);
  // 没有任何分支被折叠成常量（全是输入），树结构应保持 ite 骨架
  assert.equal(opt.kind, 'ite');
  assert.equal(opt.then.kind, 'ite');
  assert.equal(report.entries.length, 0);

  const cases = [
    { a: 1, b: 1, c: 11, d: 22, e: 33, order: ['a', 'b', 'c'], bits: '00001011' },
    { a: 1, b: -1, c: 11, d: 22, e: 33, order: ['a', 'b', 'd'], bits: '00010110' },
    { a: 0, b: 1, c: 11, d: 22, e: 33, order: ['a', 'e'], bits: '00100001' },
    { a: -5, b: 1, c: 11, d: 22, e: 33, order: ['a', 'e'], bits: '00100001' },
  ];
  for (const tc of cases) {
    const { order, bits, ...inputs } = tc;
    const cmp = compareTrees(tree, opt, inputs);
    assert.equal(cmp.match, true, JSON.stringify(cmp.differences));
    assert.deepEqual(cmp.original.reads.map((r) => r.name), order);
    assert.deepEqual(cmp.optimized.reads.map((r) => r.name), order);
    assert.equal(cmp.optimized.bits, bits);
  }
});

test('条件中“先读取后报错”的第一次错误与时序被保留', () => {
  const riskyCond = op('add', [
    inputNode('a', { width: 8 }),
    op('div', [lit(1, { width: 8 }), lit(0, { width: 8 })], { width: 8 }),
  ], { width: 8 });
  const tree = ite(riskyCond, lit(1, { width: 8 }), lit(1, { width: 8 }));
  const { tree: opt } = optimize(tree);
  assert.equal(opt.kind, 'seq'); // 条件含输入，不能整体折叠

  const cmp = compareTrees(tree, opt, { a: 7 });
  assert.equal(cmp.match, true, JSON.stringify(cmp.differences));
  assert.equal(cmp.statusEqual, true);
  assert.equal(cmp.original.status, 'error');
  assert.equal(cmp.original.error.code, 'DIV_BY_ZERO');
  assert.equal(cmp.optimized.error.code, 'DIV_BY_ZERO');
  assert.deepEqual(cmp.original.reads.map((r) => r.name), ['a']);
  assert.deepEqual(cmp.optimized.reads.map((r) => r.name), ['a']);
});

test('两个同错误分支：条件读取后，共享错误分支的第一次错误保留', () => {
  const cond = op('gt', [inputNode('c', { width: 8 }), lit(0, { width: 8 })], { width: 8 });
  const badBranch = () => op('div', [inputNode('x', { width: 8 }), lit(0, { width: 8 })], { width: 8 });
  const tree = ite(cond, badBranch(), badBranch());
  const { tree: opt } = optimize(tree);

  const cmp = compareTrees(tree, opt, { c: 1, x: 5 });
  assert.equal(cmp.match, true, JSON.stringify(cmp.differences));
  assert.equal(cmp.original.error.code, 'DIV_BY_ZERO');
  assert.equal(cmp.optimized.error.code, 'DIV_BY_ZERO');
  // 条件 c 先读；被选分支里的 x 在除零前也完成读取
  assert.deepEqual(cmp.original.reads.map((r) => r.name), ['c', 'x']);
  assert.deepEqual(cmp.optimized.reads.map((r) => r.name), ['c', 'x']);
});

test('对照器本身能识别位串/读取次序/错误码差异（防止假阳性）', () => {
  const bitsMismatch = compareTrees(lit(1, { width: 8 }), lit(2, { width: 8 }), {});
  assert.equal(bitsMismatch.match, false);
  assert.equal(bitsMismatch.bitsEqual, false);
  assert.ok(bitsMismatch.differences.some((d) => d.field === 'bits'));

  // 加法可交换、位串相同，但读取次序不同 -> 必须报 reads 差异
  const orderA = op('add', [inputNode('a', { width: 8 }), inputNode('b', { width: 8 })], { width: 8 });
  const orderB = op('add', [inputNode('b', { width: 8 }), inputNode('a', { width: 8 })], { width: 8 });
  const orderCmp = compareTrees(orderA, orderB, { a: 1, b: 2 });
  assert.equal(orderCmp.bitsEqual, true);
  assert.equal(orderCmp.readsEqual, false);
  assert.equal(orderCmp.match, false);
  assert.deepEqual(orderCmp.differences.find((d) => d.field === 'reads').original, ['a', 'b']);
  assert.deepEqual(orderCmp.differences.find((d) => d.field === 'reads').optimized, ['b', 'a']);

  const errCmp = compareTrees(
    op('div', [lit(1, { width: 8 }), lit(0, { width: 8 })], { width: 8 }),
    seq([], { kind: 'error', code: 'OVERFLOW', message: 'x' }),
    {},
  );
  assert.equal(errCmp.match, false);
  assert.equal(errCmp.errorEqual, false);
  assert.ok(errCmp.differences.some((d) => d.field === 'error'));
});

test('differentialSweep 汇总与 verifyOptimization 对一致树返回全部匹配', () => {
  const tree = ite(
    op('gt', [inputNode('a', { width: 8, signed: true }), lit(0, { width: 8, signed: true })], { width: 8, signed: true }),
    lit(1, { width: 8 }), lit(1, { width: 8 }),
  );
  const { tree: opt } = optimize(tree);
  const cases = [
    { name: 'z', inputs: { a: 0 } },
    { name: 'pos', inputs: { a: 3 } },
    { name: 'neg', inputs: { a: -3 } },
  ];
  const sweep = differentialSweep(tree, opt, cases);
  assert.equal(sweep.total, 3);
  assert.equal(sweep.matched, 3);
  assert.equal(sweep.mismatched, 0);
});
