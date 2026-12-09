// 单元名称: src/units/ledger.js
// 台账单元：把请求中的坐标交给校准核心，并组装一条本地台账记录。
function appendLedgerRecord(request) {
  const point = { x: request.seed, y: 0 };
  const calibrated = calibrateCoordinate(point);
  const record = {
    unit: request.unit,
    seed: request.seed,
    calibratedX: calibrated.x,
    at: 'synthetic-local-only'
  };
  return record;
}
