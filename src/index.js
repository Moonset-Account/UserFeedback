// 公开 API 入口。
//
// 快速示例：
//   import { lit, inputNode, op, ite, optimize, compareTrees } from './src/index.js';
//
//   const cond = op('gt', [inputNode('a', { width: 8, signed: true }), lit(0, { width: 8, signed: true })],
//                   { width: 8, signed: true });
//   const tree = ite(cond, lit(1, { width: 8 }), lit(1, { width: 8 }));
//   const { tree: optimized, report } = optimize(tree);
//   compareTrees(tree, optimized, { a: -1 }); // => { match: true, readsEqual: true, ... }

export * from './bit.js';
export * from './errors.js';
export * from './ir.js';
export { execute, evaluate } from './evaluator.js';
export { optimize } from './optimize.js';
export { compareTrees, differentialSweep, verifyOptimization } from './compare.js';
