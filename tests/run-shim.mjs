// tests/run-shim.mjs
//
// 本机默认 Node 为 v16（无内置 node:test）时的离线运行入口：
//   node --experimental-loader ./tests/_shims/loader.mjs tests/run-shim.mjs
// 在题目要求的 Node v24.15.0 上请使用原生方式：
//   node --test tests/*.test.mjs
await import('./termination.test.mjs');
const shim = await import('./_shims/node-test.mjs');
await shim.__report();
