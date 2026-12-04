// scripts/node-test-shim-loader.mjs
// 仅用于 Node 16 旁路验证：把对 node:test 的导入重定向到本地 shim。
// Node >=18 的正式验收请直接使用 node --test，无需此加载器。

export async function resolve(specifier, context, defaultResolve) {
  if (specifier === 'node:test') {
    return {
      url: new URL('./node-test-shim.mjs', import.meta.url).href,
      shortCircuit: true,
    };
  }
  return defaultResolve(specifier, context);
}
