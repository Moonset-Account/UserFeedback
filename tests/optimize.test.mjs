import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  compareTrees,
  execute,
  inputNode,
  ite,
  lit,
  logic,
  op,
  optimize,
  seq,
} from '../src/index.js';

test('纯常量算术自底向上折叠为位串常量，并登记原位置', () => {
  const tree = op('add', [
    op('mul', [lit(200, { width: 8 }), lit(200, { width: 8 })], { width: 8 }),
    lit(1, { width: 8 }),
  ], { width: 8 });

  const { tree: opt, report } = optimize(tree);
  assert.equal(opt.kind, 'lit');
  assert.equal(opt.bits, '01000001'); // 64 + 1 = 65
  assert.equal(opt.width, 8);
  assert.ok(Array.isArray(opt.origin) && opt.origin[0].path === 'root');

  const folds = report.folded.filter((f) => f.action === 'fold');
  const paths = folds.flatMap((f) => f.originPaths);
  assert.ok(paths.includes('root'));
  assert.ok(paths.includes('root.args[0]'));
  assert.ok(paths.includes('root.args[0].args[0]'));
  assert.ok(paths.includes('root.args[1]'));
  assert.equal(report.stats.nodesBefore, 5);
  assert.equal(report.stats.nodesAfter, 1);

  const cmp = compareTrees(tree, opt, {});
  assert.equal(cmp.match, true, JSON.stringify(cmp.differences));
});

test('折叠保留节点显式策略：signed/overflow 参与常量求值', () => {
  const tree = op('add', [lit(127, { width: 8, signed: true }), lit(1, { width: 8, signed: true })],
    { width: 8, signed: true, overflow: 'wrap' });
  const { tree: opt } = optimize(tree);
  assert.equal(opt.kind, 'lit');
  assert.equal(opt.bits, '10000000');

  const errTree = op('add', [lit(127, { width: 8, signed: true }), lit(1, { width: 8, signed: true })],
    { width: 8, signed: true, overflow: 'error' });
  const r = optimize(errTree);
  assert.equal(r.tree.kind, 'error');
  assert.equal(r.tree.code, 'OVERFLOW');
  assert.equal(r.report.folded[0].action, 'fold-error');
  const cmp = compareTrees(errTree, r.tree, {});
  assert.equal(cmp.match, true, JSON.stringify(cmp.differences));
  assert.equal(cmp.original.error.code, 'OVERFLOW');
  assert.equal(cmp.optimized.error.code, 'OVERFLOW');
});

test('常量除零折叠为 error 节点，对照保留首个错误码', () => {
  const tree = op('add', [
    inputNode('x', { width: 8 }),
    op('div', [lit(1, { width: 8 }), lit(0, { width: 8 })], { width: 8 }),
  ], { width: 8 });

  const { tree: opt, report } = optimize(tree);
  // 除零子树被折叠成 error；外层 add 因含 input 保留
  assert.equal(opt.kind, 'op');
  assert.equal(opt.args[1].kind, 'error');
  assert.equal(opt.args[1].code, 'DIV_BY_ZERO');
  assert.ok(report.entries.some((e) => e.action === 'fold-error' && e.path === 'root.args[1]'));

  const cmp = compareTrees(tree, opt, { x: 3 });
  assert.equal(cmp.match, true, JSON.stringify(cmp.differences));
  assert.deepEqual(cmp.original.reads.map((r) => r.name), ['x']);
  assert.deepEqual(cmp.optimized.reads.map((r) => r.name), ['x']);
  assert.equal(cmp.original.error.code, 'DIV_BY_ZERO');
});

test('恒等化简不丢失输入读取：x+0 / x*1 / x|0 / x<<0', () => {
  const cases = [
    ['add', [inputNode('x', { width: 8 }), lit(0, { width: 8 })], { width: 8 }],
    ['add', [lit(0, { width: 8 }), inputNode('x', { width: 8 })], { width: 8 }],
    ['mul', [inputNode('x', { width: 8 }), lit(1, { width: 8 })], { width: 8 }],
    ['mul', [lit(1, { width: 8 }), inputNode('x', { width: 8 })], { width: 8 }],
    ['bor', [inputNode('x', { width: 8 }), lit(0, { width: 8 })], { width: 8 }],
    ['bxor', [inputNode('x', { width: 8 }), lit(0, { width: 8 })], { width: 8 }],
    ['shl', [inputNode('x', { width: 8 }), lit(0, { width: 8 })], { width: 8 }],
    ['shr', [inputNode('x', { width: 8 }), lit(0, { width: 8 })], { width: 8 }],
  ];
  for (const [opName, args, opts] of cases) {
    const tree = op(opName, args, opts);
    const { tree: opt } = optimize(tree);
    for (const x of [0, 1, 127, 128, 255]) {
      const cmp = compareTrees(tree, opt, { x });
      assert.equal(cmp.match, true, `${opName} x=${x}: ${JSON.stringify(cmp.differences)}`);
      assert.deepEqual(cmp.optimized.reads.map((r) => r.name), ['x'], `${opName} 读取保留`);
      assert.equal(cmp.optimized.bits, cmp.original.bits);
    }
  }
});

test('会消去操作数的化简用 seq 保留读取：x*0、x&0、x|全1', () => {
  const tree = op('mul', [inputNode('x', { width: 8 }), lit(0, { width: 8 })], { width: 8 });
  const { tree: opt } = optimize(tree);
  assert.equal(opt.kind, 'seq');
  assert.equal(opt.body.kind, 'lit');
  assert.equal(opt.body.bits, '00000000');
  assert.equal(opt.steps[0].kind, 'input');

  for (const x of [0, 255, 123]) {
    const cmp = compareTrees(tree, opt, { x });
    assert.equal(cmp.match, true, JSON.stringify(cmp.differences));
    assert.deepEqual(cmp.optimized.reads.map((r) => r.name), ['x']);
    assert.equal(cmp.optimized.bits, '00000000');
  }

  const andZero = op('band', [inputNode('x', { width: 8 }), lit(0, { width: 8 })], { width: 8 });
  const optAnd = optimize(andZero).tree;
  assert.equal(optAnd.kind, 'seq');
  assert.equal(compareTrees(andZero, optAnd, { x: 200 }).match, true);

  const orAll = op('bor', [inputNode('x', { width: 8 }), lit(255, { width: 8 })], { width: 8 });
  const optOr = optimize(orAll).tree;
  assert.equal(optOr.kind, 'seq');
  const cmp = compareTrees(orAll, optOr, { x: 1 });
  assert.equal(cmp.match, true);
  assert.equal(cmp.optimized.bits, '11111111');
  assert.deepEqual(cmp.optimized.reads.map((r) => r.name), ['x']);
});

test('双重补码/双重取负在回绕策略下消去', () => {
  const dnot = op('bnot', [op('bnot', [inputNode('x', { width: 8 })], { width: 8 })], { width: 8 });
  const optDnot = optimize(dnot).tree;
  assert.equal(optDnot.kind, 'input'); // 两层 bnot 全部消去，回到输入
  assert.equal(optDnot.name, 'x');
  for (const x of [0, 1, 128, 255]) {
    assert.equal(compareTrees(dnot, optDnot, { x }).match, true, `dnot x=${x}`);
  }

  const dneg = op('neg', [op('neg', [inputNode('x', { width: 8, signed: true })], { width: 8, signed: true, overflow: 'wrap' })],
    { width: 8, signed: true, overflow: 'wrap' });
  const optDneg = optimize(dneg).tree;
  assert.equal(optDneg.kind, 'input'); // 两层 neg 全部消去
  const cmp = compareTrees(dneg, optDneg, { x: -128 }); // MIN 双负在 wrap 下仍为 MIN
  assert.equal(cmp.match, true, JSON.stringify(cmp.differences));

  // error 策略下不做双负消去（内层 MIN 取负会报错）
  const dnegErr = op('neg', [op('neg', [inputNode('x', { width: 8, signed: true })], { width: 8, signed: true, overflow: 'error' })],
    { width: 8, signed: true, overflow: 'error' });
  const optDnegErr = optimize(dnegErr).tree;
  assert.equal(optDnegErr.op, 'neg'); // 仍是两层
  const cmpErr = compareTrees(dnegErr, optDnegErr, { x: -128 });
  assert.equal(cmpErr.match, true);
  assert.equal(cmpErr.optimized.error.code, 'OVERFLOW');
});

test('常量条件 ite 直接选择分支并登记被消除分支位置', () => {
  const risky = op('div', [lit(1, { width: 8 }), lit(0, { width: 8 })], { width: 8 });
  const tree = ite(lit(1, { width: 1 }), lit(7, { width: 8 }), risky);
  const { tree: opt, report } = optimize(tree);
  assert.equal(opt.kind, 'lit');
  assert.equal(opt.bits, '00000111');
  const shortcut = report.entries.find((e) => e.action === 'shortcut' && e.path === 'root');
  assert.ok(shortcut);
  assert.deepEqual(shortcut.eliminatedPaths, ['root.else']);
  assert.equal(compareTrees(tree, opt, {}).match, true);

  const treeFalse = ite(lit(0, { width: 1 }), risky, lit(9, { width: 8 }));
  const optFalse = optimize(treeFalse).tree;
  assert.equal(optFalse.bits, '00001001');
  assert.equal(compareTrees(treeFalse, optFalse, {}).match, true);
});

test('短路逻辑常量折叠与快捷化简', () => {
  const tree = logic('and', lit(0, { width: 1 }), op('div', [lit(1), lit(0)], { width: 32 }));
  const { tree: opt } = optimize(tree);
  assert.equal(opt.kind, 'lit');
  assert.equal(opt.bits, '0'); // 右侧不可达，不折叠其除零
  assert.equal(compareTrees(tree, opt, {}).match, true);

  const treeOr = logic('or', lit(1, { width: 1 }), op('div', [lit(1), lit(0)], { width: 32 }));
  assert.equal(optimize(treeOr).tree.bits, '1');

  // 非常量左操作数保留 logic 节点，运行时仍短路
  const kept = logic('and', inputNode('a'), inputNode('b'));
  const optKept = optimize(kept).tree;
  assert.equal(optKept.kind, 'logic');
  assert.equal(compareTrees(kept, optKept, { a: 0, b: 1 }).match, true);
});

test('自比较 eq(x,x)/ne(x,x) 用 seq 保留两次求值', () => {
  const x = inputNode('x', { width: 8 });
  const treeEq = op('eq', [x, inputNode('x', { width: 8 })], { width: 8 });
  const { tree: optEq } = optimize(treeEq);
  assert.equal(optEq.kind, 'seq');
  assert.equal(optEq.body.bits, '1');
  const cmpEq = compareTrees(treeEq, optEq, { x: 42 });
  assert.equal(cmpEq.match, true);
  assert.deepEqual(cmpEq.optimized.reads.map((r) => r.name), ['x', 'x']);

  const treeNe = op('ne', [inputNode('x', { width: 8 }), inputNode('x', { width: 8 })], { width: 8 });
  const optNe = optimize(treeNe).tree;
  assert.equal(optNe.body.bits, '0');
  assert.deepEqual(compareTrees(treeNe, optNe, { x: 1 }).optimized.reads.map((r) => r.name), ['x', 'x']);
});

test('优化结果可 JSON 序列化（IR 纯数据）且不修改原树', () => {
  const tree = ite(
    op('gt', [inputNode('a', { width: 8 }), lit(0, { width: 8 })], { width: 8 }),
    lit(1, { width: 8 }), lit(1, { width: 8 }),
  );
  const snapshot = JSON.stringify(tree);
  const { tree: opt, report } = optimize(tree);
  const json = JSON.stringify(opt);
  assert.doesNotThrow(() => JSON.parse(json));
  // 序列化/反序列化后的优化树仍是可执行新树，行为不变
  const restored = JSON.parse(json);
  assert.equal(compareTrees(tree, restored, { a: 5 }).match, true);
  assert.equal(execute(restored, { a: 5 }).bits, '00000001');
  assert.equal(JSON.stringify(tree), snapshot);
  assert.ok(report.stats.nodesAfter <= report.stats.nodesBefore);
  // 原树仍可执行且行为不变
  assert.equal(execute(tree, { a: 5 }).bits, '00000001');
});
