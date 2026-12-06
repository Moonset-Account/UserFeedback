// 离线合成演示：题面重点场景 —— 两个分支同为常量时，条件读取仍被保留。
// 运行：node scripts/headline-demo.mjs
import { inputNode, ite, lit, op, optimize, compareTrees } from '../src/index.js';

const condition = op(
  'gt',
  [inputNode('a', { width: 8, signed: true }), lit(0, { width: 8, signed: true })],
  { width: 8, signed: true },
);
const original = ite(condition, lit(1, { width: 8 }), lit(1, { width: 8 }));

const { tree: optimized, report } = optimize(original);

console.log('原始树在 a=-1 时的行为：');
console.log('  ', JSON.stringify(compareTrees(original, optimized, { a: -1 }).original));
console.log('优化后树根节点：', optimized.kind, optimized.steps?.[0]?.op ?? '');
console.log('折叠/改写记录：');
for (const e of report.entries) {
  console.log(`  - ${e.action} @ ${e.path}${e.detail ? `：${e.detail}` : ''}`);
}

let allMatch = true;
for (const a of [-128, -1, 0, 1, 127]) {
  const cmp = compareTrees(original, optimized, { a });
  allMatch &&= cmp.match;
  console.log(`a=${String(a).padStart(4)}  match=${cmp.match}  bits=${cmp.optimized.bits}  reads=[${cmp.optimized.reads.map((r) => r.name).join(',')}]`);
}
console.log(allMatch ? '\n结论：同输入下两棵树的位串/错误/读取次序完全一致。' : '\n结论：存在不一致！');
process.exit(allMatch ? 0 : 1);
