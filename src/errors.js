// 表达式执行与优化中使用的错误类型。
// 所有“表达式级”错误（除零、溢出、缺输入等）都带有稳定的 code，
// 便于对照原始树与优化树的“第一次可观察错误”。

export const ErrorCode = Object.freeze({
  DIV_BY_ZERO: 'DIV_BY_ZERO',
  OVERFLOW: 'OVERFLOW',
  INPUT_MISSING: 'INPUT_MISSING',
  INPUT_INVALID: 'INPUT_INVALID',
  TREE_INVALID: 'TREE_INVALID',
  EVAL_ERROR: 'EVAL_ERROR',
});

export class ExprError extends Error {
  /**
   * @param {string} code 稳定错误码
   * @param {string} message 人类可读信息
   * @param {{path?: string|null, op?: string|null, details?: object}} [meta]
   */
  constructor(code, message, meta = {}) {
    super(message);
    this.name = 'ExprError';
    this.code = code;
    this.path = meta.path ?? null;
    this.op = meta.op ?? null;
    this.details = meta.details ?? {};
  }

  toOutcome() {
    return {
      code: this.code,
      message: this.message,
      path: this.path,
      op: this.op,
      details: this.details,
    };
  }
}

// 树结构本身非法（调用方编程错误），与执行期可观察错误区分。
export class TreeError extends Error {
  constructor(message, path = 'root') {
    super(`${message} (at ${path})`);
    this.name = 'TreeError';
    this.code = ErrorCode.TREE_INVALID;
    this.path = path;
  }
}
