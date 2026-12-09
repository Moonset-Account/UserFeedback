// 单元名称: src/units/dispatch.js
// 分发单元：按请求类型把调用路由到台账流程。
function dispatchRequest(request) {
  if (!request || typeof request !== 'object') {
    throw new Error('DISPATCH_BAD_REQUEST');
  }
  if (request.kind === 'location') {
    return appendLedgerRecord(request);
  }
  throw new Error('DISPATCH_UNKNOWN_KIND:' + request.kind);
}
