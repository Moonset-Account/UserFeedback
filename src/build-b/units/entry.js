// 单元名称: src/units/entry.js
// 入口单元：浏览器实验室与 Node 测试共用的演示调用链起点。
function runLocationDemo(seed) {
  const request = { kind: 'location', unit: 'synthetic-ledger', seed: seed };
  return dispatchRequest(request);
}
