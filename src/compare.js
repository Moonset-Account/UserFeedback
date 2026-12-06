// 同一输入下对照原始树与优化树的可观察行为：
// 返回位串、第一次可观察错误、实际输入读取次序三者是否一致。

import { execute } from './evaluator.js';
import { optimize } from './optimize.js';

function readNames(outcome) {
  return outcome.reads.map((r) => r.name);
}

function deepEqualArray(a, b) {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
  return true;
}

function publicOutcome(outcome) {
  if (outcome.ok) {
    const { ok, ...rest } = outcome;
    return { status: 'ok', ...rest };
  }
  return { status: 'error', error: outcome.error, reads: outcome.reads };
}

/**
 * 用同一份 inputs 分别执行两棵树并逐项对照。
 * @param {object} original 原始表达式树
 * @param {object} optimized 优化后的表达式树（或 optimize() 的返回 {tree,report}）
 * @param {object|Map|function} inputs 合成输入
 * @param {{compareErrorMessage?: boolean}} [options]
 */
export function compareTrees(original, optimized, inputs, options = {}) {
  const optTree = optimized && optimized.tree && optimized.report ? optimized.tree : optimized;

  const a = execute(original, inputs);
  const b = execute(optTree, inputs);

  const differences = [];

  const aStatus = a.ok ? 'ok' : 'error';
  const bStatus = b.ok ? 'ok' : 'error';
  const statusEqual = aStatus === bStatus;
  if (!statusEqual) {
    differences.push({
      field: 'status',
      original: aStatus,
      optimized: bStatus,
    });
  }

  const bitsEqual = a.ok && b.ok && a.width === b.width && a.bits === b.bits;
  if (a.ok && b.ok && !bitsEqual) {
    differences.push({
      field: 'bits',
      original: { width: a.width, bits: a.bits, hex: a.hex },
      optimized: { width: b.width, bits: b.bits, hex: b.hex },
    });
  }
  // 两者都报错时没有返回位串，位串项不参与对照（错误码在下方比较）。

  const aErr = a.ok ? null : a.error;
  const bErr = b.ok ? null : b.error;
  let errorEqual;
  if (!aErr && !bErr) errorEqual = true;
  else if (aErr && bErr) {
    errorEqual = aErr.code === bErr.code;
    if (options.compareErrorMessage && aErr.message !== bErr.message) errorEqual = false;
    if (!errorEqual) {
      differences.push({ field: 'error', original: aErr, optimized: bErr });
    } else if (options.compareErrorMessage) {
      differences.push({ field: 'error.message', original: aErr.message, optimized: bErr.message });
    }
  } else {
    errorEqual = false;
    differences.push({ field: 'error', original: aErr, optimized: bErr });
  }

  const aReads = readNames(a);
  const bReads = readNames(b);
  const readsEqual = deepEqualArray(aReads, bReads);
  if (!readsEqual) {
    differences.push({ field: 'reads', original: aReads, optimized: bReads });
  }

  return {
    match: differences.length === 0,
    bitsEqual,
    errorEqual,
    readsEqual,
    statusEqual,
    original: publicOutcome(a),
    optimized: publicOutcome(b),
    differences,
  };
}

/**
 * 对一组输入用例批量对照。
 * @param {object} original 原始树
 * @param {object} optimized 优化树或 optimize 结果
 * @param {Array<object|{name?:string, inputs:object}>} cases
 */
export function differentialSweep(original, optimized, cases) {
  const mismatches = [];
  let matched = 0;
  const results = [];

  cases.forEach((c, index) => {
    const name = c && typeof c === 'object' && 'inputs' in c && c.inputs !== undefined ? (c.name ?? `case-${index}`) : `case-${index}`;
    const inputs = c && typeof c === 'object' && 'inputs' in c ? c.inputs : c;
    const comparison = compareTrees(original, optimized, inputs);
    results.push({ index, name, match: comparison.match });
    if (comparison.match) {
      matched++;
    } else {
      mismatches.push({ index, name, inputs, comparison });
    }
  });

  return { total: cases.length, matched, mismatched: mismatches.length, mismatches, results };
}

/**
 * 便捷入口：优化树并在全部用例上对照，返回 { tree, report, sweep }。
 * 若存在不一致，抛出带首个差异的错误（供脚本/测试断言）。
 */
export function verifyOptimization(original, cases, optimizeOptions = {}) {
  const { tree, report } = optimize(original, optimizeOptions);
  const sweep = differentialSweep(original, tree, cases);
  if (sweep.mismatched > 0) {
    const first = sweep.mismatches[0];
    const diff = first.comparison.differences
      .map((d) => `${d.field}: original=${JSON.stringify(d.original)} optimized=${JSON.stringify(d.optimized)}`)
      .join('; ');
    const err = new Error(`优化前后行为不一致（case #${first.index} ${first.name}）：${diff}`);
    err.sweep = sweep;
    err.tree = tree;
    err.report = report;
    throw err;
  }
  return { tree, report, sweep };
}
