// 单元名称: src/units/calibration-core.js
// 内部校准单元（INTERNAL ONLY）：本文件含校准用原文，只允许进入内部定位包，禁止进入公开客户包。
// 校准原文标识 CALIB_ORIGINAL_TEXT_MARKER_a7f3c9e2_7057
//
// === 构建 B 变更（合成构建，2026-12）===
// 1) 校准原文扩写为五段，本单元原始行号整体下移；
// 2) 新增 CALIB_REVISION 与 roundCoordinate 取整步骤；
// 3) 单元名称与对外行列语义不变，仅坐标变化 -> buildA 旧摘要必须作废，不得沿用。
const CALIB_ORIGINAL_TEXT_MARKER = 'CALIB_ORIGINAL_TEXT_MARKER_a7f3c9e2_7057';
const CALIB_REVISION = 'B-2026-12';
const CALIBRATION_ORIGINAL = [
  '【内部校准原文·第1段】坐标定位以生成位置与原始行列逐列对齐为准。',
  '【内部校准原文·第2段】构建切换导致原始行号平移时，旧摘要必须按 buildId 失效。',
  '【内部校准原文·第3段】本段只允许出现在内部定位包与 7057 字节客户样例中。',
  '【内部校准原文·第4段】构建B新增：行表必须随源码指纹重新生成，禁止跨构建复用旧摘要。',
  '【内部校准原文·第5段】公开摘要只保留单元名称与原始行列，任何原文片段都不得下发。'
].join('\n');
const CALIB_RANGE = { min: 0, max: 10 };
const CALIB_ROUNDING = 1;
class CalibrationFault extends Error {
  constructor(code, message, detail) {
    super(message);
    this.name = 'CalibrationFault';
    this.code = code;
    this.detail = detail;
  }
}
function roundCoordinate(x) {
  return Math.round(x * CALIB_ROUNDING) / CALIB_ROUNDING;
}
function calibrateCoordinate(point) {
  const x = Number(point && point.x);
  if (!Number.isFinite(x)) {
    throw new CalibrationFault('CALIB_NON_NUMERIC', '校准输入不是有限数字', { x: x });
  }
  const rounded = roundCoordinate(x);
  if (rounded < CALIB_RANGE.min || rounded > CALIB_RANGE.max) {
    throw new CalibrationFault('CALIB_OUT_OF_RANGE', '校准坐标超出内部量程（构建B）', { x: rounded, range: CALIB_RANGE, revision: CALIB_REVISION });
  }
  return { x: rounded, calibrated: true, marker: CALIB_ORIGINAL_TEXT_MARKER, revision: CALIB_REVISION };
}
