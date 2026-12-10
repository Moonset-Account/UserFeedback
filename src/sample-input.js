/**
 * 合成输入（唯一数据来源）。
 *
 * 严格对应题面随附的公开输入样例：
 *   轨A高64、轨B高96；每轨有 [0,4)、[2,5)、[4,7) 三个区间。
 *
 * 区间采用半开区间 [start, end) 语义：
 *   - 时刻等于 start 时区间“开始有效”；
 *   - 时刻等于 end   时区间“已经结束”，不再计入覆盖数。
 * 因此样例在时刻 4：[0,4) 于 4 结束不计，[2,5) 仍有效，[4,7) 于 4 开始计入
 * → 每条轨道覆盖数为 2。
 *
 * `name` 是为了复现题面“换轨瞬间两条轨道常有同名区间”而补充的合成展示名，
 * 不改变题面给定的高度与区间数值。
 */

export const BOUNDARY_TOLERANCE = 1e-9;

export const SAMPLE_INPUT = Object.freeze({
  schema: 'dual-track-editor/sample-v1',
  title: '双轨剪辑页 · 公开合成样例',
  timeUnit: 'second',
  duration: 7,
  /** 时间轴每秒钟对应的 CSS 像素（仅影响横向尺度，不影响覆盖语义与纵向高度） */
  pixelsPerSecond: 150,
  tracks: [
    Object.freeze({
      id: 'A',
      name: '轨A',
      /** 波形返回前每轨“公开”的保留高度（CSS px），波形到达前后布局都必须保持 */
      publicHeight: 64,
      /** 旧的流式布局对照模式下，波形包到达后画布的自然高度（用于复现推挤缺陷） */
      legacyWaveHeight: 112,
      intervals: Object.freeze([
        Object.freeze({ id: 'A-i1', name: '起段', start: 0, end: 4, color: '#4f8cff' }),
        Object.freeze({ id: 'A-i2', name: '中段', start: 2, end: 5, color: '#22c3a6' }),
        Object.freeze({ id: 'A-i3', name: '尾段', start: 4, end: 7, color: '#f5a524' }),
      ]),
    }),
    Object.freeze({
      id: 'B',
      name: '轨B',
      publicHeight: 96,
      legacyWaveHeight: 132,
      intervals: Object.freeze([
        // 与轨 A 同名、同范围，但 id 带轨道前缀，换轨时不会串选。
        Object.freeze({ id: 'B-i1', name: '起段', start: 0, end: 4, color: '#a06bff' }),
        Object.freeze({ id: 'B-i2', name: '中段', start: 2, end: 5, color: '#ff6b8a' }),
        Object.freeze({ id: 'B-i3', name: '尾段', start: 4, end: 7, color: '#38bdf8' }),
      ]),
    }),
  ],
});

export function cloneInput(input = SAMPLE_INPUT) {
  return structuredClone(input);
}
