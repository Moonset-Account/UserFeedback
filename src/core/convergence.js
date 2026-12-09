/**
 * 图版汇合核心：坐标（coordinates）与注名（annotations）是两条独立请求，
 * 各自响应都携带 plateId / plateName / revision。
 *
 * 规则（对应题面）：
 *  - 后端为一组请求预留 450ms 汇合窗口，窗口内两份内容都应到齐；
 *  - 只有当两份响应自报的「图版名 + 修订编号」与读者选中的图版完全一致、
 *    且彼此一致时，才允许提交（图层首次可见）；
 *  - 超时 / 身份不一致 / 请求失败都返回结构化错误，绝不提交半成品。
 *
 * 该模块不依赖 DOM，可在浏览器与 Node 测试中直接复用。
 */

export const CONVERGENCE_WINDOW_MS = 450;

export const ConvergenceCode = Object.freeze({
  TIMEOUT: 'CONVERGENCE_TIMEOUT',
  MISMATCH: 'IDENTITY_MISMATCH',
  FAILED: 'REQUEST_FAILED',
  SUPERSEDED: 'SUPERSEDED',
});

export class ConvergenceError extends Error {
  constructor(code, message, details = {}) {
    super(message);
    this.name = 'ConvergenceError';
    this.code = code;
    this.details = details;
  }
}

/** 从响应信封中取出身份三元组。 */
export function identityOf(envelope) {
  return {
    plateId: envelope?.plateId,
    plateName: envelope?.plateName,
    revision: envelope?.revision,
  };
}

/**
 * 校验两份内容属于读者选中的同一图版与修订。
 * 成功返回规范化身份；失败抛 IDENTITY_MISMATCH。
 */
export function assertSamePlateRevision(coordinatesEnvelope, annotationsEnvelope, expected) {
  const coordinateIdentity = identityOf(coordinatesEnvelope);
  const annotationIdentity = identityOf(annotationsEnvelope);
  const problems = [];

  for (const [branch, identity] of [['coordinates', coordinateIdentity], ['annotations', annotationIdentity]]) {
    for (const field of ['plateId', 'plateName', 'revision']) {
      if (identity[field] !== expected?.[field]) {
        problems.push(
          `${branch}.${field} 响应=${JSON.stringify(identity[field])}，读者选中=${JSON.stringify(expected?.[field])}`,
        );
      }
    }
  }

  if (coordinateIdentity.plateId !== annotationIdentity.plateId) {
    problems.push(
      `两份内容图版不同：坐标=${coordinateIdentity.plateId}，注名=${annotationIdentity.plateId}`,
    );
  }
  if (coordinateIdentity.revision !== annotationIdentity.revision) {
    problems.push(
      `两份内容修订不同：坐标=${coordinateIdentity.revision}，注名=${annotationIdentity.revision}`,
    );
  }

  if (problems.length > 0) {
    throw new ConvergenceError(
      ConvergenceCode.MISMATCH,
      '坐标与注名不属于读者选中的同一图版和修订，已阻止图层首次可见',
      { problems, expected, coordinates: coordinateIdentity, annotations: annotationIdentity },
    );
  }

  return {
    plateId: coordinateIdentity.plateId,
    plateName: coordinateIdentity.plateName,
    revision: coordinateIdentity.revision,
  };
}

const defaultClock = {
  now: () => (typeof performance !== 'undefined' && performance.now ? performance.now() : Date.now()),
  setTimer: (fn, ms) => setTimeout(fn, ms),
  clearTimer: (handle) => clearTimeout(handle),
};

/**
 * 创建汇合门。返回 join({ coordinates, annotations }, expected, hooks)。
 *
 * @param {object} [options]
 * @param {number} [options.windowMs=450] 汇合窗口毫秒
 * @param {() => number} [options.now] 可注入时钟（测试用）
 * @param {(fn:Function, ms:number)=>*} [options.setTimer]
 * @param {(handle:*)=>void} [options.clearTimer]
 */
export function createConvergenceGate(options = {}) {
  const windowMs = options.windowMs ?? CONVERGENCE_WINDOW_MS;
  const now = options.now ?? defaultClock.now;
  const setTimer = options.setTimer ?? defaultClock.setTimer;
  const clearTimer = options.clearTimer ?? defaultClock.clearTimer;

  return {
    /**
     * 执行一次汇合。
     * @param {{coordinates:Promise<object>, annotations:Promise<object>}} bundle
     * @param {{plateId:string,plateName:string,revision:string}} expected
     * @param {{isCurrent?:()=>boolean, onBranch?:(key:string,info:object)=>void}} [hooks]
     */
    join(bundle, expected, hooks = {}) {
    const t0 = now();

    const track = (key, promise) =>
      Promise.resolve(promise).then(
        (value) => {
          const at = Math.round(now() - t0);
          const result = { key, ok: true, value, at };
          hooks.onBranch?.(key, { ok: true, at, envelope: value });
          return result;
        },
        (error) => {
          const at = Math.round(now() - t0);
          const result = { key, ok: false, error, at };
          hooks.onBranch?.(key, { ok: false, at, error });
          return result;
        },
      );

    const allBranches = Promise.all([
      track('coordinates', bundle.coordinates),
      track('annotations', bundle.annotations),
    ]);

    return new Promise((resolve, reject) => {
      let settled = false;

      const timer = setTimer(() => {
        if (settled) return;
        settled = true;
        reject(
          new ConvergenceError(
            ConvergenceCode.TIMEOUT,
            `450ms 汇合窗口内两份内容未到齐（窗口 ${windowMs}ms）`,
            { windowMs, elapsed: Math.round(now() - t0) },
          ),
        );
      }, windowMs);

      allBranches.then(
        (results) => {
          if (settled) return; // 超时已判定；迟到结果仅记录，绝不提交
          settled = true;
          clearTimer(timer);

          if (hooks.isCurrent && !hooks.isCurrent()) {
            reject(new ConvergenceError(ConvergenceCode.SUPERSEDED, '选择已被更新的图版取代，丢弃本次汇合结果'));
            return;
          }

          const failed = results.filter((r) => !r.ok);
          if (failed.length > 0) {
            reject(
              new ConvergenceError(ConvergenceCode.FAILED, '坐标或注名请求失败，无法汇合', {
                failures: failed.map((f) => ({
                  key: f.key,
                  message: f.error?.name === 'AbortError' ? 'aborted' : String(f.error?.message ?? f.error),
                })),
              }),
            );
            return;
          }

          const [coordinateResult, annotationResult] = results;
          try {
            const identity = assertSamePlateRevision(
              coordinateResult.value,
              annotationResult.value,
              expected,
            );
            resolve({
              identity,
              coordinates: coordinateResult.value,
              annotations: annotationResult.value,
              timings: {
                coordinatesAt: coordinateResult.at,
                annotationsAt: annotationResult.at,
                committedAt: Math.round(now() - t0),
                windowMs,
              },
            });
          } catch (error) {
            reject(error);
          }
        },
        (unexpected) => {
          if (settled) return;
          settled = true;
          clearTimer(timer);
          reject(unexpected);
        },
      );
    });
    },
  };
}
