/**
 * 标尺模块加载器（与 DOM / 网络传输解耦的纯状态机，可在 Node 下单测）。
 *
 * 题面约束（校版页主工具栏 + 快捷面板两个入口，同一会话）：
 *  1. 第一版资源能下载（HTTP 200）但在模块求值时抛错 —— 失败必须被如实记录，
 *     同版本的后续打开直接复用该失败结果，不再请求模块；
 *  2. 主工具栏与快捷面板可能在同一时刻打开同一个标尺模块 —— 同一版本的在途加载
 *     必须合并为一次请求，两个调用方拿到同一个结果；
 *  3. 发行换到第二版后，原页面下一次打开必须取得第二版的真实导出标识，
 *     绝不能沿用第一版的失败结果；
 *  4. 一次冷会话 20~30 次重复打开 + 一次发行替换，包含失败响应在内，
 *     浏览器实际请求模块的总次数最多 2 次（v1 一次、v2 一次）。
 *
 * 关键设计：缓存键是「版本化模块 URL」（内含发行版本），而不是裸模块名 "ruler"。
 * 旧实现若按模块名缓存 rejected 结果 / “本版不可用”标记，发行换版后仍会命中
 * 第一版的失败；这里换版即换键，v1 的失败条目永远不会被 v2 查到。
 */

/**
 * @typedef {Object} RulerDescriptor
 * @property {string} version   发行版本标识，例如 "v1" / "v2"
 * @property {string} url       版本化模块 URL，例如 /modules/ruler/v2/ruler.js
 * @property {string|null} [exportId] 发行清单声明的期望导出标识（仅用于核验）
 */

/**
 * @typedef {Object} RulerLoaderDeps
 * @property {() => Promise<RulerDescriptor>} resolveRelease  读取当前发行指针
 * @property {(d: RulerDescriptor) => Promise<any>} loadModule  真正加载/求值模块（浏览器里为动态 import）
 * @property {() => number} [now]  时钟（性能计时，可注入）
 */

export const LOADER_PHASE = Object.freeze({
  LOADING: 'loading',
  READY: 'ready',
  FAILED: 'failed',
});

export function createRulerLoader(deps) {
  if (!deps || typeof deps.resolveRelease !== 'function' || typeof deps.loadModule !== 'function') {
    throw new Error('createRulerLoader 需要注入 resolveRelease 与 loadModule');
  }
  const { resolveRelease, loadModule } = deps;
  const now = typeof deps.now === 'function' ? deps.now : () => (typeof performance !== 'undefined' && performance.now ? performance.now() : Date.now());

  /** @type {Map<string, LoaderEntry>} 键 = 版本化 URL */
  const entries = new Map();

  const stats = {
    openCalls: 0,        // 调用 open() 的次数（两个入口的每次打开）
    releaseResolves: 0,  // 读取发行指针的次数
    moduleLoads: 0,      // 真正发起模块加载的次数（每个版本键至多 1）
    cacheHits: 0,        // 命中已结算条目（成功或失败）的次数
    inflightMerges: 0,   // 合并到在途加载的次数
  };

  /** @type {Array<{key:string, version:string, outcome:'ready'|'failed', durationMs:number, cached:boolean}>} */
  const timings = [];

  /**
   * 打开标尺模块。
   * @param {RulerDescriptor} [hint] 测试/调用方也可直接给出版本描述（默认走发行指针）
   * @returns {Promise<any>} 模块命名空间；失败时 reject 为求值/加载错误
   */
  async function open(hint) {
    const startedAt = now();
    stats.openCalls += 1;

    const descriptor = hint ?? (await resolveRelease());
    stats.releaseResolves += hint ? 0 : 1;

    // 缓存键必须包含版本：版本化 URL 不同即不同条目，杜绝跨版本沿用失败。
    const key = descriptor.url;
    const cached = entries.get(key);

    if (cached) {
      if (cached.status === LOADER_PHASE.LOADING) {
        // 并发打开：复用同一个在途 Promise，不发起第二次模块请求。
        stats.inflightMerges += 1;
        return cached.promise;
      }
      // 已结算：成功则返回导出；失败则复用该版本的失败结果（不重试、不换版）。
      stats.cacheHits += 1;
      const durationMs = now() - startedAt;
      timings.push({ key, version: descriptor.version, outcome: cached.status, durationMs, cached: true });
      if (cached.status === LOADER_PHASE.READY) {
        return cached.exports;
      }
      return Promise.reject(cached.error);
    }

    /** @type {LoaderEntry} */
    const entry = {
      key,
      version: descriptor.version,
      url: descriptor.url,
      status: LOADER_PHASE.LOADING,
      promise: null,
      exports: null,
      error: null,
      requestedAt: startedAt,
    };
    entries.set(key, entry);
    stats.moduleLoads += 1;

    // 注意：loadModule 在这个 async 包装里被调用；浏览器传输为 `import(url)`，
    // 资源下载与模块求值都在其中，v1“200 下载但顶层求值抛错”会以 reject 形式到达。
    const settled = (async () => {
      try {
        const moduleExports = await loadModule(descriptor);
        entry.status = LOADER_PHASE.READY;
        entry.exports = moduleExports;
        timings.push({ key, version: descriptor.version, outcome: 'ready', durationMs: now() - startedAt, cached: false });
        return moduleExports;
      } catch (error) {
        entry.status = LOADER_PHASE.FAILED;
        entry.error = error;
        timings.push({ key, version: descriptor.version, outcome: 'failed', durationMs: now() - startedAt, cached: false });
        throw error;
      }
    })();

    entry.promise = settled;
    return settled;
  }

  /** 快照（供 UI / 测试读取） */
  function snapshot() {
    return {
      stats: { ...stats },
      timings: timings.slice(),
      entries: [...entries.values()].map((e) => ({
        key: e.key,
        version: e.version,
        url: e.url,
        status: e.status,
        hasExports: e.status === LOADER_PHASE.READY && e.exports != null,
        errorMessage: e.status === LOADER_PHASE.FAILED ? errorMessage(e.error) : null,
      })),
    };
  }

  /** 仅测试用：清空全部版本缓存（真实冷会话对应新建页面，不会调用） */
  function reset() {
    entries.clear();
    stats.openCalls = 0;
    stats.releaseResolves = 0;
    stats.moduleLoads = 0;
    stats.cacheHits = 0;
    stats.inflightMerges = 0;
    timings.length = 0;
  }

  return { open, snapshot, reset, _entries: entries };
}

/** @param {unknown} error */
export function errorMessage(error) {
  if (error && typeof error === 'object') {
    const anyError = /** @type {any} */ (error);
    if (typeof anyError.message === 'string' && anyError.message) return anyError.message;
    if (typeof anyError.toString === 'function') return anyError.toString();
  }
  return String(error);
}

/**
 * 浏览器默认传输：动态 import 版本化 URL。
 * - 服务器对 v1 返回 200 + 可执行 JS，但模块顶层 throw → import() reject（求值错误）；
 * - 对 v2 返回真实导出；
 * - 不传 cache-busting 参数，避免人为制造重复请求；同一 URL 的模块图由浏览器与
 *   本加载器的双层缓存保证只请求一次。
 */
export function browserLoadModule(descriptor) {
  return import(/* webpackIgnore: true */ descriptor.url);
}
