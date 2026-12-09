// LEGACY BUNDLED COPY —— 缺陷对照夹具（不是交付入口的一部分）。
// 历史做法：独立发布的乙组件把同名 "units" 运行时直接打包进自己的发布物，
// 于是网络中出现路径不同、内容相同的公共运行时副本。
// 本文件与 examples/legacy/units-jia.js 字节相同，但 URL 不同，
// 浏览器模块映射把它们视为两个模块，各请求、各求值一次。
const F = { mm: 1e-3, cm: 1e-2, m: 1, in: 0.0254, ft: 0.3048, yd: 0.9144 };
export const RUNTIME_VERSION = '1.0.0-bundled-copy';
let currentUnit = 'in';
export function setCurrentUnit(u) { currentUnit = u; }
export function getCurrentUnit() { return currentUnit; }
export function format(v, u) {
  const unit = u || currentUnit;
  const digits = unit === 'mm' ? 3 : 4;
  return v.toFixed(digits) + ' ' + unit;
}
export function readReference(meters, unit) { return format(meters / F[unit], unit); }
