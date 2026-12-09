// js/scheduler.js
// 主线程分块调度：把 N 个标记的同步采样/挂载拆成多个独立任务，
// 每个任务内的连续工作受时间预算约束，任务之间主动让出主线程。
// 目标：任何单个浏览器任务的时长都显著低于 50ms 长任务阈值。

/**
 * 选择可用的让出原语：
 * 1. scheduler.yield()（Chrome 129+，优先级调度）
 * 2. MessageChannel（宏任务，无 setTimeout 嵌套钳制）
 * 3. setTimeout(0) 兜底
 */
export function createYield() {
  const scheduler = globalThis.scheduler;
  if (scheduler && typeof scheduler.yield === 'function') {
    return () => scheduler.yield();
  }
  if (typeof MessageChannel !== 'undefined') {
    return () => new Promise((resolve) => {
      const channel = new MessageChannel();
      // 消息送达后立即关闭端口：浏览器中释放资源；Node 下避免开放的
      // MessagePort 句柄阻止测试进程退出。
      channel.port1.onmessage = () => {
        channel.port1.close();
        channel.port2.close();
        resolve();
      };
      channel.port2.postMessage(0);
    });
  }
  return () => new Promise((resolve) => {
    setTimeout(resolve, 0);
  });
}

export function defaultNow() {
  if (globalThis.performance && typeof globalThis.performance.now === 'function') {
    return () => globalThis.performance.now();
  }
  return () => Date.now();
}

/**
 * 按时间预算分块顺序处理 count 个条目。
 *
 * @param {number} count 条目数
 * @param {object} options
 * @param {(index:number)=>void} options.processOne 同步处理一个条目（采样 + DOM 挂载）
 * @param {number} [options.budgetMs=12] 单个任务块的连续工作时间预算
 * @param {()=>number} [options.now] 时钟（测试可注入假时钟）
 * @param {()=>Promise<void>} [options.yieldTo] 让出主线程
 * @param {(stat:{items:number,durationMs:number,index:number})=>void} [options.onChunk]
 * @param {()=>boolean} [options.isCancelled] 返回 true 时在当前条目后中止
 * @returns {Promise<{cancelled:boolean,processed:number,chunkStats:Array<{items:number,durationMs:number}>}>}
 */
export async function processInChunks(count, options = {}) {
  const total = Math.max(0, Math.floor(Number(count) || 0));
  const budgetMs = Number(options.budgetMs ?? 12);
  const now = options.now ?? defaultNow();
  const yieldTo = options.yieldTo ?? createYield();
  const processOne = options.processOne;
  if (typeof processOne !== 'function') {
    throw new TypeError('processInChunks: options.processOne 必须是函数');
  }

  const chunkStats = [];
  let chunkStart = now();
  let itemsInChunk = 0;

  for (let i = 0; i < total; i += 1) {
    if (options.isCancelled && options.isCancelled()) {
      return { cancelled: true, processed: i, chunkStats };
    }

    processOne(i); // 同步执行：单个标记的既有采样（约 4ms）+ 节点挂载
    itemsInChunk += 1;

    const elapsed = now() - chunkStart;
    // 超过预算且后面还有条目：结束本任务块并让出主线程。
    // 粒度是“每个标记”，因此单块最长 ≈ 预算 + 单个标记采样耗时。
    if (elapsed >= budgetMs && i < total - 1) {
      const stat = { index: chunkStats.length, items: itemsInChunk, durationMs: elapsed };
      chunkStats.push(stat);
      if (options.onChunk) options.onChunk(stat);
      await yieldTo();
      chunkStart = now();
      itemsInChunk = 0;
    }
  }

  const lastElapsed = now() - chunkStart;
  if (itemsInChunk > 0) {
    chunkStats.push({ index: chunkStats.length, items: itemsInChunk, durationMs: lastElapsed });
  }
  return { cancelled: false, processed: total, chunkStats };
}

/**
 * 旧版（题面中的故障实现）：一次性同步处理全部条目，
 * 所有标记的采样落在同一个主线程任务里。仅用于诊断对照与阳性测试。
 */
export function processSynchronously(count, processOne, now = defaultNow()) {
  const total = Math.max(0, Math.floor(Number(count) || 0));
  const start = now();
  for (let i = 0; i < total; i += 1) {
    processOne(i);
  }
  return { count: total, durationMs: now() - start };
}
