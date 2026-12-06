// 表达式执行器。
//
// 可观察语义（优化前后必须一致）：
//  1. 返回固定宽度位串 bits（及 width/signed/hex/数值视图）；
//  2. 按实际求值顺序记录输入读取 reads（每次 input 节点被求值都记一条）；
//  3. 遇到第一个表达式级错误即停止，返回 { ok:false, error, reads }，
//     error.code 为稳定错误码（DIV_BY_ZERO / OVERFLOW / INPUT_MISSING / ...）；
//  4. ite 与 logic(and/or) 短路：条件/左操作数决定是否求值另一侧；
//  5. 普通 op 的操作数严格按 args[0] -> args[1] 顺序求值（定义读取次序）。

import {
  asUintN,
  bitsFromUnsigned,
  coerceBits,
  describeBV,
  isTruthyBits,
  maskForWidth,
  signedFromBits,
  unsignedFromBits,
  valueToBits,
} from './bit.js';
import { ErrorCode, ExprError } from './errors.js';
import { argPath, joinPath, nodePolicy, validateTree } from './ir.js';

function normalizeInputs(inputs) {
  if (inputs === undefined || inputs === null) return {};
  if (inputs instanceof Map) return inputs;
  if (typeof inputs === 'function') return inputs;
  if (typeof inputs === 'object') return inputs;
  throw new ExprError(ErrorCode.TREE_INVALID, 'inputs 必须是对象、Map 或函数');
}

function readInput(name, inputs) {
  if (inputs instanceof Map) return inputs.get(name);
  if (typeof inputs === 'function') return inputs(name);
  return inputs[name];
}

/**
 * 执行树，永不抛出“表达式级”错误（语义错误进入 outcome）。
 * 树结构非法会抛 TreeError（属于调用方编程错误，optimize/validate 会提前拦截）。
 *
 * @returns {{ok:true,width:number,bits:string,signed:boolean,hex:string,unsigned:number,signedValue:number,reads:Array<{name:string,path:string}>}
 *          |{ok:false,error:object,reads:Array<{name:string,path:string}>}}
 */
export function execute(root, inputs = {}) {
  validateTree(root);
  const source = normalizeInputs(inputs);
  /** @type {Array<{name:string,path:string}>} */
  const reads = [];
  const ctx = { source, reads };

  try {
    const bv = evalNode(root, 'root', ctx);
    const value = describeBV(bv);
    return { ok: true, ...value, reads: reads.map((r) => ({ ...r })) };
  } catch (err) {
    if (err instanceof ExprError) {
      return { ok: false, error: err.toOutcome(), reads: reads.map((r) => ({ ...r })) };
    }
    throw err;
  }
}

/**
 * 执行树并在第一个可观察错误处抛出 ExprError；成功返回值描述（含位串）。
 */
export function evaluate(root, inputs = {}) {
  const outcome = execute(root, inputs);
  if (!outcome.ok) {
    const e = outcome.error;
    throw new ExprError(e.code, e.message, { path: e.path, op: e.op, details: e.details });
  }
  const { ok, reads, ...value } = outcome;
  return { ...value, reads };
}

function evalNode(node, path, ctx) {
  switch (node.kind) {
    case 'lit':
      return { width: node.width, bits: node.bits, signed: Boolean(node.signed) };

    case 'input': {
      const raw = readInput(node.name, ctx.source);
      if (raw === undefined) {
        throw new ExprError(
          ErrorCode.INPUT_MISSING,
          `缺少输入 ${JSON.stringify(node.name)}（节点宽度 ${node.width}）`,
          { path, op: 'input', details: { name: node.name, width: node.width } },
        );
      }
      let bits;
      try {
        bits = valueToBits(raw, node.width);
      } catch (cause) {
        throw new ExprError(
          ErrorCode.INPUT_INVALID,
          `输入 ${JSON.stringify(node.name)} 无法作为 ${node.width} 位整数：${cause.message}`,
          { path, op: 'input', details: { name: node.name, width: node.width, raw: String(raw) } },
        );
      }
      // 仅在成功取得并规范化输入后登记一次读取；失败的输入节点不计入已完成读取。
      ctx.reads.push({ name: node.name, path });
      return { width: node.width, bits, signed: Boolean(node.signed) };
    }

    case 'error':
      throw new ExprError(node.code ?? ErrorCode.EVAL_ERROR, node.message ?? '优化后的错误节点被求值', {
        path,
        op: node.op ?? null,
        details: { ...(node.details ?? {}), ...(node.originPath ? { originPath: node.originPath } : {}) },
      });

    case 'seq': {
      node.steps.forEach((step, i) => {
        evalNode(step, `${path}.steps[${i}]`, ctx); // 丢弃值，但保留读取/错误次序
      });
      return evalNode(node.body, joinPath(path, 'body'), ctx);
    }

    case 'convert': {
      const bv = evalNode(node.value, joinPath(path, 'value'), ctx);
      // 与 op 操作数强制转换同一规则：零扩展或保留低 width 位。
      return { width: node.width, bits: coerceBits(bv.bits, bv.width, node.width), signed: Boolean(node.signed) };
    }

    case 'ite': {
      const test = evalNode(node.test, joinPath(path, 'test'), ctx);
      const chosen = isTruthyBits(test.bits) ? node.then : node.else;
      const branchKey = isTruthyBits(test.bits) ? 'then' : 'else';
      return evalNode(chosen, joinPath(path, branchKey), ctx);
    }

    case 'logic': {
      const left = evalNode(node.left, joinPath(path, 'left'), ctx);
      const leftTrue = isTruthyBits(left.bits);
      if (node.op === 'and') {
        if (!leftTrue) return boolBV(false); // 短路：right 不求值
        const right = evalNode(node.right, joinPath(path, 'right'), ctx);
        return boolBV(isTruthyBits(right.bits));
      }
      // or
      if (leftTrue) return boolBV(true); // 短路：right 不求值
      const right = evalNode(node.right, joinPath(path, 'right'), ctx);
      return boolBV(isTruthyBits(right.bits));
    }

    case 'op':
      return evalOp(node, path, ctx);

    default:
      throw new ExprError(ErrorCode.TREE_INVALID, `执行器不认识的节点 kind=${node.kind}`, { path });
  }
}

function boolBV(flag) {
  return { width: 1, bits: flag ? '1' : '0', signed: false };
}

function coerceOperand(bv, width) {
  return { width, bits: coerceBits(bv.bits, bv.width, width) };
}

function evalOp(node, path, ctx) {
  const policy = nodePolicy(node);
  const { width: W, signed, trunc, overflow } = policy;
  const argBVs = node.args.map((arg, i) => evalNode(arg, argPath(path, i), ctx));
  const args = argBVs.map((bv) => coerceOperand(bv, W));

  // ---------- 比较：结果为 1 位布尔 ----------
  if (['eq', 'ne', 'lt', 'le', 'gt', 'ge'].includes(node.op)) {
    const [x, y] = args;
    const ax = signed ? signedFromBits(x.bits, W) : unsignedFromBits(x.bits);
    const ay = signed ? signedFromBits(y.bits, W) : unsignedFromBits(y.bits);
    let flag;
    switch (node.op) {
      case 'eq': flag = ax === ay; break;
      case 'ne': flag = ax !== ay; break;
      case 'lt': flag = ax < ay; break;
      case 'le': flag = ax <= ay; break;
      case 'gt': flag = ax > ay; break;
      case 'ge': flag = ax >= ay; break;
      default: flag = false;
    }
    return boolBV(flag);
  }

  // ---------- 位运算 ----------
  if (node.op === 'band' || node.op === 'bor' || node.op === 'bxor') {
    const [x, y] = args.map((a) => unsignedFromBits(a.bits));
    let p;
    if (node.op === 'band') p = x & y;
    else if (node.op === 'bor') p = x | y;
    else p = x ^ y;
    return bvFromPattern(asUintN(p, W), W, signed);
  }
  if (node.op === 'bnot') {
    const u = unsignedFromBits(args[0].bits);
    return bvFromPattern((~u) & maskForWidth(W), W, signed);
  }
  if (node.op === 'shl' || node.op === 'shr') {
    const n = unsignedFromBits(args[1].bits); // 移位量按 W 位无符号模式解释
    if (n >= BigInt(W)) {
      return bvFromPattern(0n, W, signed);
    }
    const shift = Number(n);
    if (node.op === 'shl') {
      const u = unsignedFromBits(args[0].bits);
      return bvFromPattern(asUintN(u << BigInt(shift), W), W, signed);
    }
    if (signed) {
      const s = signedFromBits(args[0].bits, W); // 有符号 -> 算术右移
      return bvFromPattern(asUintN(s >> BigInt(shift), W), W, signed);
    }
    const u = unsignedFromBits(args[0].bits); // 无符号 -> 逻辑右移
    return bvFromPattern(u >> BigInt(shift), W, signed);
  }

  // ---------- 算术 ----------
  const [xArg, yArg] = args;
  const a = signed ? signedFromBits(xArg.bits, W) : unsignedFromBits(xArg.bits);

  if (node.op === 'neg') {
    return finalizeArith(-a, W, signed, trunc, overflow, path, node.op);
  }

  const b = signed ? signedFromBits(yArg.bits, W) : unsignedFromBits(yArg.bits);

  if (node.op === 'div' || node.op === 'mod') {
    if (b === 0n) {
      throw new ExprError(
        ErrorCode.DIV_BY_ZERO,
        `${node.op} 遇到除数为 0（${W} 位${signed ? '有符号' : '无符号'}）`,
        { path, op: node.op, details: { width: W, signed, op: node.op } },
      );
    }
    const r = node.op === 'div' ? a / b : a % b; // BigInt 除法/取模均向零截断
    return finalizeArith(r, W, signed, trunc, overflow, path, node.op);
  }

  let r;
  switch (node.op) {
    case 'add': r = a + b; break;
    case 'sub': r = a - b; break;
    case 'mul': r = a * b; break;
    default:
      throw new ExprError(ErrorCode.TREE_INVALID, `未实现的算术 op=${node.op}`, { path });
  }
  return finalizeArith(r, W, signed, trunc, overflow, path, node.op);
}

function bvFromPattern(patternUnsigned, width, signed) {
  return { width, bits: bitsFromUnsigned(patternUnsigned, width), signed: Boolean(signed) };
}

/**
 * 按节点声明的溢出行为与结果截断方式把精确整数落回 W 位。
 * trunc='low'：取低 W 位（二补码回绕）。
 * overflow='error'：精确结果超出可表示范围即抛 OVERFLOW（第一个可观察错误）。
 * overflow='saturate'：钳到该符号域的极值。
 * overflow='wrap'：直接按 trunc 落位（默认）。
 */
function finalizeArith(r, width, signed, trunc, overflow, path, op) {
  void trunc; // 当前规范仅定义 'low' 截断；策略已在 nodePolicy 中校验并随节点保留
  const lo = signed ? -(1n << BigInt(width - 1)) : 0n;
  const hi = signed ? (1n << BigInt(width - 1)) - 1n : maskForWidth(width);

  if (r < lo || r > hi) {
    if (overflow === 'error') {
      throw new ExprError(
        ErrorCode.OVERFLOW,
        `${op} 结果 ${r.toString()} 超出 ${width} 位${signed ? '有符号' : '无符号'}表示范围 [${lo.toString()}, ${hi.toString()}]`,
        {
          path,
          op,
          details: {
            width,
            signed,
            overflow,
            result: r.toString(),
            min: lo.toString(),
            max: hi.toString(),
          },
        },
      );
    }
    if (overflow === 'saturate') {
      r = r < lo ? lo : hi;
    }
  }
  return bvFromPattern(asUintN(r, width), width, signed);
}
