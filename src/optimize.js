// 常量折叠与化简模块。
//
// 核心不变量（由 tests/preservation.test.mjs 与 tests/differential.test.mjs
// 的对照测试持续验证）：
//   optimize(tree) 产出的新树与原树在同一输入下
//     - 返回相同位串 bits；
//     - 第一次可观察错误 code 相同；
//     - 实际输入读取次序（名字序列）相同。
//
// 关键策略：
//  * 自底向上递归；任何不含 input 的子树直接用执行器在空输入下求值，
//    成功则折叠为 lit（位串常量），语义错误则折叠为 error 节点；
//  * 代数化简只在“不会丢掉原本会执行的读取/错误”的前提下进行：
//    凡重写会丢弃某个必被求值的操作数，就用 seq 把它作为前置步骤保留；
//  * ite 两个分支化简为同一棵树（含同为一个常量）时，不能直接返回常量，
//    而是改写成 seq([condition], sharedBranch)，条件中的读取与可能错误
//    原样保留；
//  * 短路条件遇到常量条件可直接选择已优化分支；常量短路另一侧不会被求值，
//    丢弃是安全的，并在 report 中登记被消除节点的原位置。

import { execute } from './evaluator.js';
import {
  argPath,
  CMP_OPS,
  containsInput,
  countNodes,
  enumeratePaths,
  hasObservableEffect,
  joinPath,
  nodePolicy,
  originEntry,
  sameStructure,
  stampOrigin,
  validateTree,
} from './ir.js';
import { coerceBits, unsignedFromBits } from './bit.js';

/**
 * 优化表达式树。
 * @param {object} root 符合 src/ir.js 约定的表达式树
 * @returns {{tree: object, report: OptimizeReport}}
 */
export function optimize(root) {
  validateTree(root);
  /** @type {OptimizeReport} */
  const report = {
    schema: 'fixed-width-expr-optimizer/report@1',
    entries: [],
    folded: [],
    stats: { nodesBefore: countNodes(root), nodesAfter: 0, transforms: 0, folds: 0, foldErrors: 0 },
  };
  let seq = 0;
  const nextId = () => `t${String(++seq).padStart(3, '0')}`;

  const record = (entry) => {
    const full = { id: nextId(), ...entry };
    report.entries.push(full);
    report.stats.transforms++;
    if (full.action === 'fold') {
      report.folded.push(full);
      report.stats.folds++;
    } else if (full.action === 'fold-error') {
      report.folded.push(full);
      report.stats.foldErrors++;
    }
    return full;
  };

  const tree = optimizeNode(root, 'root', record);
  report.stats.nodesAfter = countNodes(tree);
  return { tree, report };
}

function optimizeNode(node, path, record) {
  switch (node.kind) {
    case 'lit':
      return { ...node };

    case 'input':
      return { ...node };

    case 'error':
      return { ...node };

    case 'seq': {
      const steps = node.steps.map((s, i) => optimizeNode(s, `${path}.steps[${i}]`, record));
      const body = optimizeNode(node.body, joinPath(path, 'body'), record);
      return foldIfStatic({ kind: 'seq', steps, body }, path, node, record);
    }

    case 'convert': {
      const value = optimizeNode(node.value, joinPath(path, 'value'), record);
      return foldIfStatic({ kind: 'convert', width: node.width, signed: node.signed, value }, path, node, record);
    }

    case 'ite': {
      const test = optimizeNode(node.test, joinPath(path, 'test'), record);
      const then = optimizeNode(node.then, joinPath(path, 'then'), record);
      const elseNode = optimizeNode(node.else, joinPath(path, 'else'), record);
      let n = { kind: 'ite', test, then, else: elseNode };
      n = applyIteRules(n, path, node, record);
      return foldIfStatic(n, path, node, record);
    }

    case 'logic': {
      const left = optimizeNode(node.left, joinPath(path, 'left'), record);
      const right = optimizeNode(node.right, joinPath(path, 'right'), record);
      let n = { kind: 'logic', op: node.op, left, right };
      n = applyLogicRules(n, path, node, record);
      return foldIfStatic(n, path, node, record);
    }

    case 'op': {
      const args = node.args.map((a, i) => optimizeNode(a, argPath(path, i), record));
      const pol = nodePolicy(node); // 同时兼容 width/w、sign 等别名字段
      let n = {
        kind: 'op',
        op: node.op,
        width: pol.width,
        signed: pol.signed,
        trunc: pol.trunc,
        overflow: pol.overflow,
        args,
      };
      n = applyOpRules(n, path, node, record);
      return foldIfStatic(n, path, node, record);
    }

    default:
      // validateTree 已保证不会到达；防御性抛出。
      throw new Error(`optimize: 未知节点 kind=${node.kind}`);
  }
}

/**
 * 若变换结果不含输入节点，则用执行器做一次纯常量求值，
 * 折叠为 lit 或 error；并登记被折叠子树的全部原始路径。
 */
function foldIfStatic(n, path, originalNode, record) {
  if (containsInput(n)) return n;

  const outcome = execute(n, {});
  const originPaths = enumeratePaths(originalNode, path);
  const baseEntry = originEntry(path, originalNode);

  if (outcome.ok) {
    const replacement = {
      kind: 'lit',
      width: outcome.width,
      signed: outcome.signed,
      bits: outcome.bits,
      origin: [baseEntry],
    };
    record({
      action: 'fold',
      path,
      kind: originalNode.kind,
      op: originalNode.op ?? (originalNode.kind === 'logic' ? `logic.${originalNode.op}` : undefined),
      detail: '纯常量子树求值成功，折叠为位串常量',
      value: { width: outcome.width, signed: outcome.signed, bits: outcome.bits, hex: outcome.hex },
      originPaths,
      replacement: 'lit',
    });
    return replacement;
  }

  const e = outcome.error;
  const replacement = {
    kind: 'error',
    code: e.code,
    message: e.message,
    op: e.op ?? null,
    details: e.details ?? {},
    origin: [baseEntry],
    originPaths,
  };
  record({
    action: 'fold-error',
    path,
    kind: originalNode.kind,
    op: originalNode.op ?? (originalNode.kind === 'logic' ? `logic.${originalNode.op}` : undefined),
    detail: '纯常量子树求值产生第一个可观察错误，折叠为 error 节点',
    error: { code: e.code, message: e.message, details: e.details },
    originPaths,
    replacement: 'error',
  });
  return replacement;
}

// ---------------- ite / 短路逻辑规则 ----------------

function applyIteRules(n, path, original, record) {
  const { test, then: thenNode, else: elseNode } = n;

  // 条件已折叠为必然报错节点：两个分支原本都不会执行。
  if (test.kind === 'error') {
    record({
      action: 'shortcut',
      path,
      kind: 'ite',
      detail: '条件折叠为错误节点，直接以该错误节点替代条件表达式',
      replacement: 'condition-error',
      eliminatedPaths: [joinPath(path, 'then'), joinPath(path, 'else')],
    });
    stampOrigin(test, originEntry(path, original, { note: 'ite-condition-error' }));
    return test;
  }

  // 条件是常量位串：按短路语义选择唯一会被求值的分支。
  if (test.kind === 'lit') {
    const truthy = /1/.test(test.bits);
    const chosen = truthy ? thenNode : elseNode;
    const dropped = truthy ? elseNode : thenNode;
    const chosenKey = truthy ? 'then' : 'else';
    const droppedKey = truthy ? 'else' : 'then';
    record({
      action: 'shortcut',
      path,
      kind: 'ite',
      detail: `常量条件 ${test.bits} 为${truthy ? '真' : '假'}，保留 ${chosenKey} 分支，${droppedKey} 分支按短路语义不求值`,
      conditionBits: test.bits,
      selectedPath: joinPath(path, chosenKey),
      eliminatedPaths: [joinPath(path, droppedKey)],
      replacement: `branch:${chosenKey}`,
    });
    stampOrigin(chosen, originEntry(path, original, { note: `ite-constant-test-selected-${chosenKey}` }));
    void dropped;
    return chosen;
  }

  // 两个分支化简后结构相同（包括同为一个常量）：
  // 原树仍会先完整求值条件（可能有读取/错误），再求分支。
  // 用 seq 保留条件的可观察效果，再产出共享分支。
  if (sameStructure(thenNode, elseNode)) {
    const preserved = {
      kind: 'seq',
      steps: [test],
      body: thenNode,
      origin: [originEntry(path, original, { note: 'equal-branches-preserve-condition-reads' })],
    };
    record({
      action: 'preserve-equal-branches',
      path,
      kind: 'ite',
      detail: '两个分支化简为同一棵树/同一常量；改为 seq(条件, 共享分支) 以保留条件中的读取次序与错误',
      conditionPath: joinPath(path, 'test'),
      branchPaths: [joinPath(path, 'then'), joinPath(path, 'else')],
      replacement: 'seq',
    });
    return preserved;
  }

  return n;
}

function applyLogicRules(n, path, original, record) {
  const { left, right } = n;

  if (left.kind === 'error') {
    record({
      action: 'shortcut',
      path,
      kind: 'logic',
      op: `logic.${n.op}`,
      detail: '左操作数折叠为错误节点，短路逻辑直接传播该错误',
      eliminatedPaths: [joinPath(path, 'right')],
      replacement: 'left-error',
    });
    stampOrigin(left, originEntry(path, original, { note: 'logic-left-error' }));
    return left;
  }

  if (left.kind === 'lit') {
    const leftTrue = /1/.test(left.bits);
    if (n.op === 'and' && !leftTrue) {
      const zero = { kind: 'lit', width: 1, signed: false, bits: '0' };
      stampOrigin(zero, originEntry(path, original, { note: 'and-false-shortcut' }));
      record({
        action: 'shortcut',
        path,
        kind: 'logic',
        op: 'logic.and',
        detail: 'and 左操作数为常量假，结果恒 0；右操作数按短路语义原本就不求值',
        conditionBits: left.bits,
        eliminatedPaths: [joinPath(path, 'right')],
        replacement: 'lit:0',
      });
      return zero;
    }
    if (n.op === 'or' && leftTrue) {
      const one = { kind: 'lit', width: 1, signed: false, bits: '1' };
      stampOrigin(one, originEntry(path, original, { note: 'or-true-shortcut' }));
      record({
        action: 'shortcut',
        path,
        kind: 'logic',
        op: 'logic.or',
        detail: 'or 左操作数为常量真，结果恒 1；右操作数按短路语义原本就不求值',
        conditionBits: left.bits,
        eliminatedPaths: [joinPath(path, 'right')],
        replacement: 'lit:1',
      });
      return one;
    }
  }

  // 其余情况（左为非常量，或常量但不足以短路）保留 logic 节点，
  // 由执行器在运行时实施短路；若两侧均为常量，foldIfStatic 会折叠。
  return n;
}

// ---------------- 代数化简规则 ----------------

function coercedLit(node, width) {
  if (node.kind !== 'lit') return null;
  return { bits: coerceBits(node.bits, node.width, width), width };
}

function litIsZero(node, width) {
  const c = coercedLit(node, width);
  return c !== null && unsignedFromBits(c.bits) === 0n;
}

function litIsOne(node, width) {
  const c = coercedLit(node, width);
  return c !== null && unsignedFromBits(c.bits) === 1n;
}

function litIsAllOnes(node, width) {
  const c = coercedLit(node, width);
  return c !== null && c.bits === '1'.repeat(width);
}

/** 节点在不执行时可静态确定的结果位宽；动态宽度节点返回 null。 */
function staticResultWidth(node) {
  if (node.kind === 'op') return CMP_OPS.includes(node.op) ? 1 : node.width;
  if (node.kind === 'lit' || node.kind === 'input' || node.kind === 'convert') return node.width;
  return null; // ite / logic / seq / error 的宽度或成败在运行时确定
}

/**
 * 保证替换节点产出的位串宽度等于原 op 的结果宽度：
 * 宽度不一致时包一层与执行器操作数强制转换同语义的 convert。
 * 这保证“返回位串”的长度与内容在化简前后完全一致（混合位宽树尤其需要）。
 */
function ensureResultWidth(node, width, signed) {
  if (staticResultWidth(node) === width) return node;
  return { kind: 'convert', width, signed: Boolean(signed), value: node };
}

function widthConstant(width, signed, bit) {
  // bit 为单个字符 '0'/'1'，生成宽度恰好为 width 的常量位串。
  const ch = bit === '1' ? '1' : '0';
  return { kind: 'lit', width, signed: Boolean(signed), bits: ch.repeat(width) };
}

/** 恒等改写：直接返回保留下来的子节点（必要时补 convert），并登记原位置。 */
function identityRule(child, path, original, detail, record) {
  record({ action: 'rewrite', path, kind: original.kind, op: original.op, detail, replacement: 'identity-child' });
  const target = CMP_OPS.includes(original.op) ? 1 : original.width;
  const wrapped = ensureResultWidth(child, target, original.signed);
  return stampOrigin(wrapped, originEntry(path, original, { note: detail }));
}

/**
 * 把“结果是常量 constNode（已规范化为原 op 结果宽度），但某个必被求值的
 * 操作数 effectNode 被丢弃”的改写落地：
 * effectNode 有读取/错误效果时包成 seq([effectNode], constNode)；否则直接返回常量。
 */
function preserveDiscarded(effectNode, constNode, path, original, detail, record) {
  if (hasObservableEffect(effectNode)) {
    const seqNode = {
      kind: 'seq',
      steps: [effectNode],
      body: constNode,
      origin: [originEntry(path, original, { note: detail })],
    };
    record({
      action: 'preserve-effect',
      path,
      kind: original.kind,
      op: original.op,
      detail: `${detail}；被丢弃操作数含读取/错误，已包入 seq 保留其求值次序`,
      replacement: 'seq',
    });
    return seqNode;
  }
  record({ action: 'rewrite', path, kind: original.kind, op: original.op, detail, replacement: 'constant' });
  return stampOrigin(constNode, originEntry(path, original, { note: detail }));
}

function applyOpRules(n, path, original, record) {
  const W = n.width;

  switch (n.op) {
    case 'add': {
      const [a, b] = n.args;
      if (litIsZero(b, W)) return identityRule(a, path, original, 'add(x, 0) = x（丢弃的是纯常量 0）', record);
      if (litIsZero(a, W)) return identityRule(b, path, original, 'add(0, x) = x（丢弃的是纯常量 0）', record);
      break;
    }

    case 'sub': {
      const [a, b] = n.args;
      if (litIsZero(b, W)) return identityRule(a, path, original, 'sub(x, 0) = x（丢弃的是纯常量 0）', record);
      if (litIsZero(a, W)) {
        // sub(0, x) == neg(x)，沿用同一套位宽/符号/截断/溢出策略。
        const neg = {
          kind: 'op', op: 'neg', width: n.width, signed: n.signed, trunc: n.trunc, overflow: n.overflow, args: [b],
          origin: [originEntry(path, original, { note: 'sub(0,x) -> neg(x)' })],
        };
        record({ action: 'rewrite', path, kind: 'op', op: 'sub', detail: 'sub(0, x) 改写为同策略 neg(x)', replacement: 'op:neg' });
        return neg;
      }
      break;
    }

    case 'mul': {
      const [a, b] = n.args;
      const zeroW = widthConstant(W, n.signed, '0');
      if (litIsOne(b, W)) return identityRule(a, path, original, 'mul(x, 1) = x（丢弃的是纯常量 1）', record);
      if (litIsOne(a, W)) return identityRule(b, path, original, 'mul(1, x) = x（丢弃的是纯常量 1）', record);
      if (litIsZero(b, W)) return preserveDiscarded(a, zeroW, path, original, 'mul(x, 0) = 0', record);
      if (litIsZero(a, W)) return preserveDiscarded(b, widthConstant(W, n.signed, '0'), path, original, 'mul(0, x) = 0', record);
      break;
    }

    case 'band': {
      const [a, b] = n.args;
      if (litIsAllOnes(b, W)) return identityRule(a, path, original, 'band(x, 全1) = x', record);
      if (litIsAllOnes(a, W)) return identityRule(b, path, original, 'band(全1, x) = x', record);
      if (litIsZero(b, W)) return preserveDiscarded(a, widthConstant(W, n.signed, '0'), path, original, 'band(x, 0) = 0', record);
      if (litIsZero(a, W)) return preserveDiscarded(b, widthConstant(W, n.signed, '0'), path, original, 'band(0, x) = 0', record);
      break;
    }

    case 'bor': {
      const [a, b] = n.args;
      if (litIsZero(b, W)) return identityRule(a, path, original, 'bor(x, 0) = x', record);
      if (litIsZero(a, W)) return identityRule(b, path, original, 'bor(0, x) = x', record);
      if (litIsAllOnes(b, W)) return preserveDiscarded(a, widthConstant(W, n.signed, '1'), path, original, 'bor(x, 全1) = 全1', record);
      if (litIsAllOnes(a, W)) return preserveDiscarded(b, widthConstant(W, n.signed, '1'), path, original, 'bor(全1, x) = 全1', record);
      break;
    }

    case 'bxor': {
      const [a, b] = n.args;
      if (litIsZero(b, W)) return identityRule(a, path, original, 'bxor(x, 0) = x', record);
      if (litIsZero(a, W)) return identityRule(b, path, original, 'bxor(0, x) = x', record);
      if (litIsAllOnes(b, W)) {
        const not = { kind: 'op', op: 'bnot', width: W, signed: n.signed, trunc: 'low', overflow: 'wrap', args: [a],
          origin: [originEntry(path, original, { note: 'bxor(x, 全1) -> bnot(x)' })] };
        record({ action: 'rewrite', path, kind: 'op', op: 'bxor', detail: 'bxor(x, 全1) 改写为 bnot(x)', replacement: 'op:bnot' });
        return not;
      }
      if (litIsAllOnes(a, W)) {
        const not = { kind: 'op', op: 'bnot', width: W, signed: n.signed, trunc: 'low', overflow: 'wrap', args: [b],
          origin: [originEntry(path, original, { note: 'bxor(全1, x) -> bnot(x)' })] };
        record({ action: 'rewrite', path, kind: 'op', op: 'bxor', detail: 'bxor(全1, x) 改写为 bnot(x)', replacement: 'op:bnot' });
        return not;
      }
      break;
    }

    case 'bnot': {
      const a = n.args[0];
      if (a.kind === 'op' && a.op === 'bnot' && a.width === n.width) {
        // bnot(bnot(x)) = x：消去内外两层，返回宽度归一化后的最内层操作数。
        record({ action: 'rewrite', path, kind: 'op', op: 'bnot', detail: 'bnot(bnot(x)) = x（位补两次恒等，消去两层）', replacement: 'inner-operand' });
        const canceled = ensureResultWidth(a.args[0], n.width, n.signed);
        return stampOrigin(canceled, originEntry(path, original, { note: 'double-bnot-cancelled' }));
      }
      break;
    }

    case 'neg': {
      const a = n.args[0];
      if (
        a.kind === 'op' && a.op === 'neg' &&
        a.width === n.width && a.signed === n.signed &&
        n.overflow === 'wrap' && a.overflow === 'wrap' &&
        n.trunc === 'low' && a.trunc === 'low'
      ) {
        // 两层均为回绕策略时 neg(neg(x)) 在位模式上恒等（含 MIN 自回绕）。
        record({ action: 'rewrite', path, kind: 'op', op: 'neg', detail: 'neg(neg(x)) = x（两层均为回绕策略，消去两层）', replacement: 'inner-operand' });
        const canceled = ensureResultWidth(a.args[0], n.width, n.signed);
        return stampOrigin(canceled, originEntry(path, original, { note: 'double-neg-cancelled' }));
      }
      break;
    }

    case 'shl':
    case 'shr': {
      const [a, b] = n.args;
      if (litIsZero(b, W)) return identityRule(a, path, original, `${n.op}(x, 0) = x`, record);
      break;
    }

    case 'eq':
    case 'ne': {
      const [a, b] = n.args;
      if (sameStructure(a, b)) {
        // 两个操作数是结构相同的两棵子树（树中为两个独立求值位置）：
        // eq(x,x)=1 / ne(x,x)=0；但两侧原本都会求值，读取次序必须保留，
        // 因此用 seq 依次求值两个操作数，再给出常量布尔结果。
        const result = { kind: 'lit', width: 1, signed: false, bits: n.op === 'eq' ? '1' : '0' };
        const preserved = {
          kind: 'seq',
          steps: [a, b],
          body: result,
          origin: [originEntry(path, original, { note: `self-${n.op}-preserve-both-operands` })],
        };
        record({
          action: 'preserve-effect',
          path,
          kind: 'op',
          op: n.op,
          detail: `${n.op}(${n.op === 'eq' ? '同一结构' : '同一结构'}, 同结构) 恒为 ${n.op === 'eq' ? '1' : '0'}；seq 保留两个操作数的依次求值`,
          replacement: 'seq',
        });
        return preserved;
      }
      break;
    }

    default:
      break;
  }

  return n;
}
