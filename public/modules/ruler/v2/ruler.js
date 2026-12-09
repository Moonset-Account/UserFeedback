/**
 * 标尺模块 · 第二版（合成修复发行）
 * ------------------------------------------------------------
 * 发行替换后的真实版本：模块正常求值，并导出可被两个入口取得的
 * “真实导出的标识” RULER_EXPORT_ID 与标尺工厂 createRuler。
 * 所有内容均为合成数据，仅用于 localhost 前端功能/性能验证。
 */

export const RULER_MODULE_NAME = 'ruler';
export const RULER_VERSION = '2.1.0';
/** 第二版真实导出标识：两个入口成功打开后都必须取得这同一个值 */
export const RULER_EXPORT_ID = 'ruler-core@2.1.0+synth-uid49679';

const TICK_COUNT = 21; // 0..20，每 5 格一个主刻度

/**
 * 创建一个合成标尺实例。
 * @param {{ unit?: string, tickCount?: number }} [options]
 */
export function createRuler(options = {}) {
  const unit = options.unit || 'px';
  const tickCount = Number.isInteger(options.tickCount) && options.tickCount > 1 ? options.tickCount : TICK_COUNT;
  const ticks = Array.from({ length: tickCount }, (_, index) => ({
    index,
    major: index % 5 === 0,
    label: index % 5 === 0 ? String(index) : '',
  }));

  return {
    kind: 'ruler',
    moduleName: RULER_MODULE_NAME,
    version: RULER_VERSION,
    exportId: RULER_EXPORT_ID,
    unit,
    ticks,
    /** 把像素跨度换算为标尺读数（纯合成计算） */
    measure(pixelSpan) {
      const step = 10;
      return { value: Math.round((Number(pixelSpan) || 0) / step), unit };
    },
  };
}

const rulerModule = {
  RULER_MODULE_NAME,
  RULER_VERSION,
  RULER_EXPORT_ID,
  createRuler,
  default: { RULER_MODULE_NAME, RULER_VERSION, RULER_EXPORT_ID, createRuler },
};

export default rulerModule;
