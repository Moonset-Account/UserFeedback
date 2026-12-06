// 测试专用：确定性随机合成树与输入用例生成器（仅本地合成数据，无外部依赖）。
import { inputNode, ite, lit, logic, op, seq } from '../src/index.js';

export function mulberry32(seed) {
  let a = seed >>> 0;
  return function rng() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function pick(rng, arr) {
  return arr[Math.floor(rng() * arr.length)];
}

export function randInt(rng, min, max) {
  return min + Math.floor(rng() * (max - min + 1));
}

export const INPUT_NAMES = ['a', 'b', 'c'];
export const WIDTHS = [8, 16, 32];

const BOUNDARY_VALUES = [
  0, 1, -1, 2, 3, 7, 8, 15, 16, 127, 128, 255, 256, 1000,
  32767, -32768, 32768, 65535, 65536,
  2147483647, -2147483648, 2147483648, 4294967295,
];

export function genScalar(rng) {
  if (rng() < 0.65) return pick(rng, BOUNDARY_VALUES);
  const span = pick(rng, [16, 256, 1000, 65536, 2 ** 31]);
  return randInt(rng, -span, span);
}

export function genInputs(rng, caseCount = 24, names = INPUT_NAMES) {
  const cases = [];
  // 固定边界套件：每个名字轮流取边界值组合
  for (let i = 0; i < 12; i++) {
    const inputs = {};
    for (const name of names) inputs[name] = BOUNDARY_VALUES[(i * 3 + names.indexOf(name)) % BOUNDARY_VALUES.length];
    cases.push({ name: `boundary-${i}`, inputs });
  }
  for (let i = 0; i < caseCount - 12; i++) {
    const inputs = {};
    for (const name of names) inputs[name] = genScalar(rng);
    cases.push({ name: `random-${i}`, inputs });
  }
  return cases;
}

function genLeaf(rng, { forceInput = false } = {}) {
  const useInput = forceInput || rng() < 0.45;
  const width = pick(rng, WIDTHS);
  const signed = rng() < 0.5;
  if (useInput) return inputNode(pick(rng, INPUT_NAMES), { width, signed });
  const litWidth = rng() < 0.12 ? 1 : width;
  return lit(genScalar(rng), { width: litWidth, signed });
}

function policy(rng) {
  const overflow = pick(rng, ['wrap', 'wrap', 'wrap', 'error', 'saturate']);
  return { width: pick(rng, WIDTHS), signed: rng() < 0.5, trunc: 'low', overflow };
}

const ARITH = ['add', 'sub', 'mul', 'div', 'mod', 'neg'];
const BIT = ['band', 'bor', 'bxor', 'bnot', 'shl', 'shr'];
const CMP = ['eq', 'ne', 'lt', 'le', 'gt', 'ge'];

export function genTree(rng, depth = 0) {
  if (depth >= 3 || rng() < 0.28) return genLeaf(rng);

  const roll = rng();
  if (roll < 0.5) {
    const p = policy(rng);
    const group = rng();
    const ops = group < 0.5 ? ARITH : group < 0.8 ? BIT : CMP;
    const opName = pick(rng, ops);
    if (opName === 'neg' || opName === 'bnot') {
      return op(opName, [genTree(rng, depth + 1)], p);
    }
    return op(opName, [genTree(rng, depth + 1), genTree(rng, depth + 1)], p);
  }
  if (roll < 0.72) {
    return ite(genTree(rng, depth + 1), genTree(rng, depth + 1), genTree(rng, depth + 1));
  }
  if (roll < 0.88) {
    return logic(pick(rng, ['and', 'or']), genTree(rng, depth + 1), genTree(rng, depth + 1));
  }
  return seq([genTree(rng, depth + 1)], genTree(rng, depth + 1));
}

/**
 * 生成题面重点形状：条件任意（含读取/运算），两个分支化简后是同一个常量
 * 或同一棵简单子树，用于验证条件读取被 seq 保留。
 */
export function genEqualBranchTree(rng) {
  const cond = rng() < 0.5
    ? op(pick(rng, CMP), [genLeaf(rng, { forceInput: true }), lit(pick(rng, [0, 1, 127, 255]), { width: 8 })],
        { width: pick(rng, WIDTHS), signed: rng() < 0.5 })
    : op(pick(rng, ['add', 'sub', 'band']), [genLeaf(rng, { forceInput: true }), genLeaf(rng)], policy(rng));

  const kind = rng();
  if (kind < 0.5) {
    const v = pick(rng, [0, 1, 42, 255, 0xdead]);
    const w = pick(rng, WIDTHS);
    return ite(cond, lit(v, { width: w }), lit(v, { width: w }));
  }
  // 两个分支是结构相同的“读取 + 恒等化简”子树
  const name = pick(rng, INPUT_NAMES);
  const w = pick(rng, WIDTHS);
  const makeBranch = () => op('add', [inputNode(name, { width: w }), lit(0, { width: w })], { width: w });
  return ite(cond, makeBranch(), makeBranch());
}

/** 生成一批确定性合成树（普通随机树 + 重点同常量分支树）。 */
export function genTreeBatch(seed, count) {
  const rng = mulberry32(seed);
  const trees = [];
  for (let i = 0; i < count; i++) {
    trees.push(i % 3 === 0 ? genEqualBranchTree(rng) : genTree(rng, 0));
  }
  return trees;
}
