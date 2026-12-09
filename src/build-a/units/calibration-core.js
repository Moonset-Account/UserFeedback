// 单元名称: src/units/calibration-core.js
// 内部校准单元（INTERNAL ONLY）：本文件含校准用原文，只允许进入内部定位包，禁止进入公开客户包。
// 校准原文标识 CALIB_ORIGINAL_TEXT_MARKER_a7f3c9e2_7057
const CALIB_ORIGINAL_TEXT_MARKER = 'CALIB_ORIGINAL_TEXT_MARKER_a7f3c9e2_7057';
const CALIBRATION_ORIGINAL = [
  '【内部校准原文·第1段】坐标定位以生成位置与原始行列逐列对齐为准。',
  '【内部校准原文·第2段】构建切换导致原始行号平移时，旧摘要必须按 buildId 失效。',
  '【内部校准原文·第3段】本段只允许出现在内部定位包与 7057 字节客户样例中。'
].join('\n');
const CALIB_RANGE = { min: 0, max: 10 };
class CalibrationFault extends Error {
  constructor(code, message, detail) {
    super(message);
    this.name = 'CalibrationFault';
    this.code = code;
    this.detail = detail;
  }
}
function calibrateCoordinate(point) {
  const x = Number(point && point.x);
  if (!Number.isFinite(x)) {
    throw new CalibrationFault('CALIB_NON_NUMERIC', '校准输入不是有限数字', { x: x });
  }
  if (x < CALIB_RANGE.min || x > CALIB_RANGE.max) {
    throw new CalibrationFault('CALIB_OUT_OF_RANGE', '校准坐标超出内部量程', { x: x, range: CALIB_RANGE });
  }
  return { x: x, calibrated: true, marker: CALIB_ORIGINAL_TEXT_MARKER };
}
