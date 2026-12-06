import { test } from 'node:test';
import assert from 'node:assert/strict';
import { optimize, differentialSweep } from '../src/index.js';
import { genTreeBatch, genInputs, mulberry32 } from './support.mjs';

// 大规模合成对照：每棵随机树（含混合位宽、三种溢出策略、短路、seq、
// 以及题面重点的“同常量分支”形状）都与优化树在同一批输入上比较
// 位串 / 首个错误码 / 读取次序。
const SEEDS = [20261207, 48823, 777];
const TREES_PER_SEED = 24;
const CASES_PER_TREE = 20;

test('随机合成树批量对照：优化前后行为完全一致', () => {
  let totalComparisons = 0;
  const failures = [];

  for (const seed of SEEDS) {
    const trees = genTreeBatch(seed, TREES_PER_SEED);
    const rng = mulberry32(seed ^ 0x9e3779b9);
    trees.forEach((tree, i) => {
      const cases = genInputs(rng, CASES_PER_TREE);
      const { tree: opt, report } = optimize(tree);

      // 报告必须是纯数据且每条折叠记录都带原路径
      JSON.stringify(report);
      for (const entry of report.entries) {
        assert.ok(typeof entry.path === 'string' && entry.path.startsWith('root'), `entry 路径非法: ${entry.path}`);
      }

      const sweep = differentialSweep(tree, opt, cases);
      totalComparisons += sweep.total;
      if (sweep.mismatched > 0) {
        failures.push({ seed, treeIndex: i, first: sweep.mismatches[0] });
      }
    });
  }

  assert.equal(failures.length, 0, JSON.stringify(failures.slice(0, 3), null, 2));
  assert.ok(totalComparisons >= SEEDS.length * TREES_PER_SEED * CASES_PER_TREE);
  // 把规模信息挂到断言消息外不可行，这里用 console 记录实测覆盖量
  console.log(`[differential] 完成 ${SEEDS.length * TREES_PER_SEED} 棵树 × ${CASES_PER_TREE} 用例 = ${totalComparisons} 次对照，全部一致`);
});

test('固定种子回归：重点形状（同常量分支）在边界输入下逐棵一致', () => {
  const trees = genTreeBatch(99, 12); // 每 3 棵有 1 棵 equal-branch 重点树
  const rng = mulberry32(99);
  let headlineCount = 0;
  trees.forEach((tree, i) => {
    const isHeadline = i % 3 === 0;
    if (isHeadline) headlineCount++;
    const cases = genInputs(rng, 30);
    const { tree: opt } = optimize(tree);
    const sweep = differentialSweep(tree, opt, cases);
    assert.equal(sweep.mismatched, 0, `tree#${i} 不一致: ${JSON.stringify(sweep.mismatches[0]?.comparison?.differences)}`);
    if (isHeadline) {
      // 重点树优化后应出现 seq 保留结构或被整体折叠为 error/lit（条件纯常量时）
      const json = JSON.stringify(opt);
      assert.ok(json.includes('"kind":"seq"') || opt.kind === 'lit' || opt.kind === 'error',
        `headline tree#${i} 优化形状异常: ${opt.kind}`);
    }
  });
  assert.ok(headlineCount >= 4);
  console.log(`[differential] 固定种子回归 ${trees.length} 棵树（含 ${headlineCount} 棵同分支重点树）全部一致`);
});
