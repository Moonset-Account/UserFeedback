// 表达式树 IR：纯数据、可 JSON 序列化（内部不持有 BigInt）。
//
// 节点种类：
//   lit    { kind:'lit', width, signed, bits }                 常量位串
//   input  { kind:'input', name, width, signed }               输入节点（执行时记录读取次序）
//   op     { kind:'op', op, width, signed, trunc, overflow, args }
//          算术/位运算/比较；width ∈ {8,16,32}；比较结果为 width=1 的位串
//   ite    { kind:'ite', test, then, else }                    短路条件
//   logic  { kind:'logic', op:'and'|'or', left, right }        短路逻辑
//   seq    { kind:'seq', steps:[...], body }                   按序执行 steps（丢弃值）后求 body
//          —— 优化器用于保留条件/被丢弃操作数的读取与错误次序
//   convert { kind:'convert', width, signed, value }          位模式宽度转换（零扩展/低位移除），
//          与 op 对操作数的强制转换完全一致；用于化简时保持结果位串宽度不变
//   error  { kind:'error', code, message, ... }                折叠出的“必然报错”节点
//
// 每个 op 节点显式携带：
//   width    运算位宽 8 | 16 | 32
//   signed   true=有符号二补码解释，false=无符号
//   trunc    结果落位方式，目前规范值 'low'（取低 width 位，别名 wrap/mod/mod2/truncate）
//   overflow 越界行为 'wrap'（回绕）| 'error'（抛 OVERFLOW）| 'saturate'（钳到极值）

import { INTEGER_WIDTHS, normalizeBitString, valueToBits } from './bit.js';
import { TreeError } from './errors.js';

export const ARITH_OPS = Object.freeze(['add', 'sub', 'mul', 'div', 'mod', 'neg']);
export const BIT_OPS = Object.freeze(['band', 'bor', 'bxor', 'bnot', 'shl', 'shr']);
export const CMP_OPS = Object.freeze(['eq', 'ne', 'lt', 'le', 'gt', 'ge']);
export const OP_NAMES = Object.freeze([...ARITH_OPS, ...BIT_OPS, ...CMP_OPS]);
const UNARY_OPS = new Set(['neg', 'bnot']);

export const TRUNC_MODES = Object.freeze({
  low: 'low',
  wrap: 'low',
  mod: 'low',
  mod2: 'low',
  truncate: 'low',
});

export const OVERFLOW_MODES = Object.freeze({
  wrap: 'wrap',
  error: 'error',
  throw: 'error',
  'throw-error': 'error',
  saturate: 'saturate',
  clamp: 'saturate',
  saturated: 'saturate',
});

export function normalizeWidth(w, { allowBool = false } = {}) {
  const n = typeof w === 'string' ? Number(w) : w;
  if (allowBool && n === 1) return 1;
  if (!INTEGER_WIDTHS.includes(n)) {
    throw new TreeError(`运算位宽必须是 8/16/32，收到 ${JSON.stringify(w)}`);
  }
  return n;
}

export function normalizeSigned(opts = {}) {
  if (typeof opts.signed === 'boolean') return opts.signed;
  const s = opts.sign ?? opts.signedness ?? opts.isSigned;
  if (s === 'signed' || s === true || s === 1 || s === '1') return true;
  if (s === 'unsigned' || s === false || s === 0 || s === '0') return false;
  return false;
}

export function normalizeTrunc(t) {
  if (t === undefined || t === null) return 'low';
  const key = String(t).toLowerCase();
  const mapped = TRUNC_MODES[key];
  if (!mapped) throw new TreeError(`不支持的结果截断方式 trunc=${JSON.stringify(t)}`);
  return mapped;
}

export function normalizeOverflow(o) {
  if (o === undefined || o === null) return 'wrap';
  const key = String(o).toLowerCase();
  const mapped = OVERFLOW_MODES[key];
  if (!mapped) throw new TreeError(`不支持的溢出行为 overflow=${JSON.stringify(o)}`);
  return mapped;
}

/** 从（可能使用别名的）原始节点上读取规范化策略。 */
export function nodePolicy(node) {
  return {
    width: normalizeWidth(node.width ?? node.w),
    signed: normalizeSigned({ signed: node.signed, sign: node.sign ?? node.signedness }),
    trunc: normalizeTrunc(node.trunc ?? node.truncation ?? node.resultTrunc),
    overflow: normalizeOverflow(node.overflow ?? node.onOverflow ?? node.overflowBehavior),
  };
}

export function lit(value, opts = {}) {
  const width = opts.width ?? opts.w ?? 32;
  const signed = normalizeSigned(opts);
  let bits;
  if (opts.bits !== undefined) {
    bits = normalizeBitString(opts.bits, width, { allowLongerTruncate: true });
  } else if (value !== undefined) {
    bits = valueToBits(value, width, opts.radix ?? 'auto');
  } else {
    throw new TreeError('lit 需要提供 value 或 bits');
  }
  const node = { kind: 'lit', width, signed, bits };
  if (opts.origin) node.origin = opts.origin;
  return node;
}

export function litBits(bits, opts = {}) {
  return lit(undefined, { ...opts, bits });
}

export function boolLit(value) {
  return { kind: 'lit', width: 1, signed: false, bits: value ? '1' : '0' };
}

export function inputNode(name, opts = {}) {
  if (typeof name !== 'string' || name.length === 0) {
    throw new TreeError('input 节点需要非空字符串 name');
  }
  return {
    kind: 'input',
    name,
    width: normalizeWidth(opts.width ?? opts.w ?? 32),
    signed: normalizeSigned(opts),
  };
}

export function op(opName, args, opts = {}) {
  if (!OP_NAMES.includes(opName)) {
    throw new TreeError(`未知运算 ${JSON.stringify(opName)}，支持：${OP_NAMES.join(', ')}`);
  }
  const argList = Array.isArray(args) ? args : [args];
  const expected = UNARY_OPS.has(opName) ? 1 : 2;
  if (argList.length !== expected) {
    throw new TreeError(`运算 ${opName} 需要 ${expected} 个操作数，收到 ${argList.length}`);
  }
  return {
    kind: 'op',
    op: opName,
    width: normalizeWidth(opts.width ?? opts.w ?? 32),
    signed: normalizeSigned(opts),
    trunc: normalizeTrunc(opts.trunc ?? opts.truncation),
    overflow: normalizeOverflow(opts.overflow ?? opts.onOverflow),
    args: argList,
  };
}

export const arith = op;

export function ite(test, thenNode, elseNode) {
  return { kind: 'ite', test, then: thenNode, else: elseNode };
}

export function logic(opName, left, right) {
  if (opName !== 'and' && opName !== 'or') {
    throw new TreeError(`logic 只支持 'and'/'or'，收到 ${JSON.stringify(opName)}`);
  }
  return { kind: 'logic', op: opName, left, right };
}

export function seq(steps, body) {
  return { kind: 'seq', steps: Array.isArray(steps) ? steps : [steps], body };
}

/** 位模式宽度转换节点：把 value 的位串按 coerceBits 规则变到 width。 */
export function convertNode(value, width, opts = {}) {
  const w = typeof width === 'string' ? Number(width) : width;
  if (!Number.isInteger(w) || w < 1 || w > 32) {
    throw new TreeError(`convert.width 必须是 1..32 的整数，收到 ${JSON.stringify(width)}`);
  }
  return { kind: 'convert', width: w, signed: normalizeSigned(opts), value };
}

export function errorNode(code, message, extra = {}) {
  return { kind: 'error', code, message, ...extra };
}

// ---------- 路径约定：根为 'root'，子路径如 root.args[0]、root.test ----------

export function joinPath(parent, segment) {
  return parent ? `${parent}.${segment}` : segment;
}

export function argPath(parent, index) {
  return `${parent}.args[${index}]`;
}

const NODE_KINDS = new Set(['lit', 'input', 'op', 'ite', 'logic', 'seq', 'convert', 'error']);

/** 递归校验树形状与策略字段；非法即抛 TreeError（执行/优化前调用）。 */
export function validateTree(root, path = 'root', seen = new Set()) {
  if (root === null || typeof root !== 'object') {
    throw new TreeError('节点必须是对象', path);
  }
  if (seen.has(root)) {
    throw new TreeError('表达式必须是树（不允许共享/环）', path);
  }
  seen.add(root);
  const kind = root.kind;
  if (!NODE_KINDS.has(kind)) {
    throw new TreeError(`未知节点 kind=${JSON.stringify(kind)}`, path);
  }
  switch (kind) {
    case 'lit': {
      if (!Number.isInteger(root.width) || root.width < 1 || root.width > 32) {
        throw new TreeError('lit.width 必须是 1..32 的整数', path);
      }
      if (typeof root.bits !== 'string' || !/^[01]+$/.test(root.bits) || root.bits.length !== root.width) {
        throw new TreeError(`lit.bits 必须是长度 ${root.width} 的 0/1 字符串`, path);
      }
      if (typeof root.signed !== 'boolean') throw new TreeError('lit.signed 必须是布尔值', path);
      break;
    }
    case 'input': {
      if (typeof root.name !== 'string' || !root.name) throw new TreeError('input.name 非法', path);
      normalizeWidth(root.width);
      if (typeof root.signed !== 'boolean') throw new TreeError('input.signed 必须是布尔值', path);
      break;
    }
    case 'op': {
      if (!OP_NAMES.includes(root.op)) throw new TreeError(`未知 op=${root.op}`, path);
      nodePolicy(root); // 规范化并校验 width/trunc/overflow
      const expected = UNARY_OPS.has(root.op) ? 1 : 2;
      if (!Array.isArray(root.args) || root.args.length !== expected) {
        throw new TreeError(`op.${root.op} 需要 ${expected} 个 args`, path);
      }
      root.args.forEach((a, i) => validateTree(a, argPath(path, i), seen));
      break;
    }
    case 'ite':
      validateTree(root.test, joinPath(path, 'test'), seen);
      validateTree(root.then, joinPath(path, 'then'), seen);
      validateTree(root.else, joinPath(path, 'else'), seen);
      break;
    case 'logic':
      if (root.op !== 'and' && root.op !== 'or') throw new TreeError('logic.op 非法', path);
      validateTree(root.left, joinPath(path, 'left'), seen);
      validateTree(root.right, joinPath(path, 'right'), seen);
      break;
    case 'seq':
      if (!Array.isArray(root.steps)) throw new TreeError('seq.steps 必须是数组', path);
      root.steps.forEach((s, i) => validateTree(s, `${path}.steps[${i}]`, seen));
      validateTree(root.body, joinPath(path, 'body'), seen);
      break;
    case 'convert':
      if (!Number.isInteger(root.width) || root.width < 1 || root.width > 32) {
        throw new TreeError('convert.width 必须是 1..32 的整数', path);
      }
      if (typeof root.signed !== 'boolean') throw new TreeError('convert.signed 必须是布尔值', path);
      validateTree(root.value, joinPath(path, 'value'), seen);
      break;
    case 'error':
      if (typeof root.code !== 'string' || !root.code) throw new TreeError('error.code 非法', path);
      break;
  }
}

/** 枚举原始子树内全部节点路径（含根路径），用于折叠位置登记。 */
export function enumeratePaths(node, base = 'root') {
  const paths = [base];
  const walk = (n, p) => {
    if (!n || typeof n !== 'object') return;
    if (n.kind === 'op') n.args.forEach((a, i) => { const cp = argPath(p, i); paths.push(cp); walk(a, cp); });
    else if (n.kind === 'ite') {
      for (const [key, child] of [['test', n.test], ['then', n.then], ['else', n.else]]) {
        const cp = joinPath(p, key); paths.push(cp); walk(child, cp);
      }
    } else if (n.kind === 'logic') {
      for (const [key, child] of [['left', n.left], ['right', n.right]]) {
        const cp = joinPath(p, key); paths.push(cp); walk(child, cp);
      }
    } else if (n.kind === 'seq') {
      n.steps.forEach((s, i) => { const cp = `${p}.steps[${i}]`; paths.push(cp); walk(s, cp); });
      const bp = joinPath(p, 'body'); paths.push(bp); walk(n.body, bp);
    } else if (n.kind === 'convert') {
      const cp = joinPath(p, 'value'); paths.push(cp); walk(n.value, cp);
    }
  };
  walk(node, base);
  return paths;
}

export function countNodes(node) {
  let count = 0;
  const walk = (n) => {
    if (!n || typeof n !== 'object') return;
    count++;
    if (n.kind === 'op') n.args.forEach(walk);
    else if (n.kind === 'ite') { walk(n.test); walk(n.then); walk(n.else); }
    else if (n.kind === 'logic') { walk(n.left); walk(n.right); }
    else if (n.kind === 'seq') { n.steps.forEach(walk); walk(n.body); }
    else if (n.kind === 'convert') walk(n.value);
  };
  walk(node);
  return count;
}

/** 子树是否包含输入节点（决定能否纯常量求值）。 */
export function containsInput(node) {
  let found = false;
  const walk = (n) => {
    if (found || !n || typeof n !== 'object') return;
    if (n.kind === 'input') { found = true; return; }
    if (n.kind === 'op') n.args.forEach(walk);
    else if (n.kind === 'ite') { walk(n.test); walk(n.then); walk(n.else); }
    else if (n.kind === 'logic') { walk(n.left); walk(n.right); }
    else if (n.kind === 'seq') { n.steps.forEach(walk); walk(n.body); }
    else if (n.kind === 'convert') walk(n.value);
  };
  walk(node);
  return found;
}

/** 子树是否带可观察副作用：输入读取或必然报错节点。 */
export function hasObservableEffect(node) {
  let found = false;
  const walk = (n) => {
    if (found || !n || typeof n !== 'object') return;
    if (n.kind === 'input' || n.kind === 'error') { found = true; return; }
    if (n.kind === 'op') n.args.forEach(walk);
    else if (n.kind === 'ite') { walk(n.test); walk(n.then); walk(n.else); }
    else if (n.kind === 'logic') { walk(n.left); walk(n.right); }
    else if (n.kind === 'seq') { n.steps.forEach(walk); walk(n.body); }
    else if (n.kind === 'convert') walk(n.value);
  };
  walk(node);
  return found;
}

/**
 * 结构相等（忽略优化器附加的 origin/meta/id 等注解）。
 * 用于判定条件两个分支是否化简为同一棵树。
 */
export function sameStructure(a, b) {
  if (a === b) return true;
  if (typeof a !== 'object' || a === null || typeof b !== 'object' || b === null) return a === b;
  const keysA = Object.keys(a).filter((k) => !IGNORE_KEYS.has(k)).sort();
  const keysB = Object.keys(b).filter((k) => !IGNORE_KEYS.has(k)).sort();
  if (keysA.length !== keysB.length) return false;
  for (let i = 0; i < keysA.length; i++) {
    const k = keysA[i];
    if (k !== keysB[i]) return false;
    const va = a[k];
    const vb = b[k];
    if (Array.isArray(va) || Array.isArray(vb)) {
      if (!Array.isArray(va) || !Array.isArray(vb) || va.length !== vb.length) return false;
      for (let j = 0; j < va.length; j++) if (!sameStructure(va[j], vb[j])) return false;
    } else if (typeof va === 'object' && va !== null && typeof vb === 'object' && vb !== null) {
      if (!sameStructure(va, vb)) return false;
    } else if (va !== vb) {
      return false;
    }
  }
  return true;
}

const IGNORE_KEYS = new Set(['origin', 'meta', 'id', 'optId', 'loc', 'originPaths']);

/** 生成折叠位置注解对象。 */
export function originEntry(path, node, extra = {}) {
  const entry = { path, kind: node?.kind ?? null };
  if (node?.kind === 'op') entry.op = node.op;
  if (node?.kind === 'ite') entry.construct = 'ite';
  if (node?.kind === 'logic') entry.op = `logic.${node.op}`;
  return { ...entry, ...extra };
}

export function stampOrigin(node, entry) {
  if (!node || typeof node !== 'object') return node;
  if (Array.isArray(node.origin)) node.origin.push(entry);
  else node.origin = [entry];
  return node;
}
