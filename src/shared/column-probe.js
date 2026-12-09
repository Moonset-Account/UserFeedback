// 共享列校准单元（构建 A/B 内容完全一致）：
// 用真实 V8 调用帧逐列核对“堆栈列 -> 原始列”的映射，不依赖任何外部源码映射库。
function columnProbeCall() {
  return COLUMN_PROBE_TARGET_XYZ();
}
