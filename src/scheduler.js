/**
 * 分面计数请求调度器。
 *
 * 约束（题面）：
 *  - 后端一次最多同时服务四个分面 => 任一时刻在途请求不得超过 4 个；
 *  - 慢分面不能把已空闲的槽留到整组结束 => 任一请求一结束就立刻补位，
 *    而不是等整组（或等最慢的那个）结束后再发下一批；
 *  - 计数按原分面顺序齐全 => 结果按任务下标落位，与完成先后无关。
 */

export const DEFAULT_CONCURRENCY = 4;

/**
 * 以固定并发上限执行一组任务。
 *
 * @param {Array<() => Promise<any>>} tasks 任务数组，下标即分面顺序。
 * @param {number} concurrency 并发上限（普通读槽位数），默认 4。
 * @param {object} [hooks] 观测钩子，仅用于监控/测试，不影响调度。
 * @param {(index: number, inFlight: number) => void} [hooks.onStart]
 * @param {(index: number, inFlight: number) => void} [hooks.onSettle]
 * @returns {Promise<{results: Array<{status:'fulfilled',value:any}|{status:'rejected',reason:any}>, maxInFlight: number}>}
 *   results[i] 对应 tasks[i]，顺序齐全；maxInFlight 为本次批次的峰值在途数。
 */
export function runFacetBatch(tasks, concurrency = DEFAULT_CONCURRENCY, hooks = {}) {
  if (!Number.isInteger(concurrency) || concurrency < 1) {
    return Promise.reject(new RangeError('concurrency 必须是 >= 1 的整数'));
  }
  const results = new Array(tasks.length);
  if (tasks.length === 0) {
    return Promise.resolve({ results, maxInFlight: 0 });
  }

  let nextIndex = 0;
  let inFlight = 0;
  let maxInFlight = 0;
  let settled = 0;

  return new Promise((resolve) => {
    // 只要存在空闲槽且还有未派发的任务，就立刻派发。
    // 每个任务一 settle 就再次调用 launch() 补位，
    // 因此慢任务仍在途时，快任务空出的槽会立刻被后续短分面占用。
    const launch = () => {
      while (inFlight < concurrency && nextIndex < tasks.length) {
        const index = nextIndex;
        nextIndex += 1;
        inFlight += 1;
        if (inFlight > maxInFlight) maxInFlight = inFlight;
        if (hooks.onStart) hooks.onStart(index, inFlight);
        Promise.resolve()
          .then(() => tasks[index]())
          .then(
            (value) => {
              results[index] = { status: 'fulfilled', value };
            },
            (reason) => {
              results[index] = { status: 'rejected', reason };
            }
          )
          .finally(() => {
            inFlight -= 1;
            settled += 1;
            if (hooks.onSettle) hooks.onSettle(index, inFlight);
            if (settled === tasks.length) {
              resolve({ results, maxInFlight });
            } else {
              launch();
            }
          });
      }
    };
    launch();
  });
}
