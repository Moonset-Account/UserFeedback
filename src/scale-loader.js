// 可选刻度模块加载器：
// 关键约束——本文件只在函数体内使用动态 import()，顶层绝不静态引用 scale-panel，
// 因此首屏模块瀑布中不会出现刻度脚本请求。
// 加载器对“进行中/已完成”的加载做记忆化：整次访问无论打开多少次面板，
// 浏览器模块图与本加载器都只会真正下载一次 scale-panel.js。

/**
 * 可注入 import 函数的记忆化加载器（便于单元测试去重与失败重试）。
 * @param {(specifier: string) => Promise<any>} importFn
 * @param {string} [specifier]
 */
export function createMemoizedLoader(importFn, specifier = './scale-panel.js') {
  /** @type {Promise<any> | null} */
  let inflight = null;
  /** @type {any | null} */
  let loadedModule = null;

  function load() {
    if (loadedModule) return Promise.resolve(loadedModule);
    if (!inflight) {
      inflight = Promise.resolve()
        .then(() => importFn(specifier))
        .then(
          (mod) => {
            loadedModule = mod;
            return mod;
          },
          (error) => {
            // 加载失败时清除进行中状态，允许用户重试（成功路径仍严格只下载一次）。
            inflight = null;
            throw error;
          },
        );
    }
    return inflight;
  }

  function reset() {
    inflight = null;
    loadedModule = null;
  }

  return { load, reset, get loadedModule() { return loadedModule; } };
}

// 应用实际使用的单例：动态导入相对本文件的同目录刻度模块。
export const scaleLoader = createMemoizedLoader((specifier) => import(specifier));
