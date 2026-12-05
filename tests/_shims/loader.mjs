// tests/_shims/loader.mjs
//
// Node 16 兼容用 ESM loader（实验特性）：把 node:test 重定向到本地垫片，
// node:assert 仍使用内置模块。Node >= 18 运行 `node --test` 时不会用到。
// 同时兼容新旧两版 loader 钩子签名（Node 16 返回 URL 字符串，新版返回对象）。
import { fileURLToPath, pathToFileURL } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const shimTest = pathToFileURL(join(here, 'node-test.mjs')).href;

export async function resolve(specifier, context, defaultResolve) {
  if (specifier === 'node:test') {
    if (defaultResolve) {
      // 新版 Node（18~20 实验钩子）
      try {
        return { url: shimTest, shortCircuit: true };
      } catch {
        /* fall through */
      }
    }
    // Node 16：resolve 钩子返回 URL 字符串
    return shimTest;
  }
  if (defaultResolve) return defaultResolve(specifier, context);
  return new URL(specifier, context.parentURL).href;
}
