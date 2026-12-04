// interval-rate-join 公开 API 入口。
//
// 主入口：
//   import { settleAll, IntervalBilling } from './src/index.mjs';
//
// - settleAll({ resources, rates, usages, options })：一次性纯函数整批结算。
// - IntervalBilling：有状态算子，支持 insertRateVersion() 事后插入历史修订并只重取受影响切片。
// - computeSlicesForUsage(...)：单条用量的纯切片计算。
// - 精确算术工具：parseDecimal / formatFixed / roundRationalScaled / amountForSlice。

export {
  IntervalBilling,
  settleAll,
  computeSlicesForUsage,
  computeSettlementForUsage,
  normalizeRate,
  normalizeUsage,
  diffSettlements,
  sliceIdentity,
  sliceFingerprint,
} from './billing.mjs';

export {
  parseDecimal,
  formatFixed,
  roundRationalScaled,
  amountForSlice,
  allocatedQuantityForSlice,
  toEpochMs,
  toIso,
} from './exact.mjs';

export { buildTree } from './tree.mjs';
