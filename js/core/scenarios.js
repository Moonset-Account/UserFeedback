// 全部为合成输入（单位：毫秒，相对整场零点），不含任何真实业务数据。

/** 题面公开样例：四条曝光区间 + 另一个业务 other/window 的一条记录。 */
export const SAMPLE_INTERVALS = [
  { start: 0, end: 7, label: '样例记录①' },
  { start: 3, end: 8, label: '样例记录②（嵌套观察窗重复）' },
  { start: 8, end: 10, label: '样例记录③' },
  { start: 12, end: 12, label: '样例记录④（零长度）' },
];

/** 其他业务在同一性能时间线中的同名后缀记录（全名 other/window，共享 /window 后缀）。 */
export const FOREIGN_RECORD = {
  name: 'other/window',
  business: 'other',
  suffix: '/window',
  durationMs: 24,
  offsetMs: 1000,
};

/**
 * 第一轮的标签事件流：
 * P1/P2 交叉重叠（开序 P1,P2；关序 P1,P2），
 * P3 与前一段端点相接，P4 为零长度。
 * FIFO 配对后恰好重建出题面四条样例区间。
 */
export const ROUND_ONE_EVENTS = [
  { label: 'P1', kind: 'open', t: 0 },
  { label: 'P2', kind: 'open', t: 3 },
  { label: 'P1', kind: 'close', t: 7 },
  { label: 'P2', kind: 'close', t: 8 },
  { label: 'P3', kind: 'open', t: 8 },
  { label: 'P3', kind: 'close', t: 10 },
  { label: 'P4', kind: 'open', t: 12 },
  { label: 'P4', kind: 'close', t: 12 },
];

/**
 * 第二轮（帧界之后）：复用同一批短标签名 s0/e0… 与通道名 exposure/window。
 * W1/W2 是嵌套观察窗：打开顺序 W1,W2，关闭顺序 W2,W1（相反 / LIFO）。
 * P5 与 W1 段端点相接；Z 为零长度。
 * 并集 = [0,13)，整场 13ms。
 */
export const ROUND_TWO_EVENTS = [
  { label: 'W1', kind: 'open', t: 0 },
  { label: 'W2', kind: 'open', t: 2 },
  { label: 'W2', kind: 'close', t: 6 },
  { label: 'W1', kind: 'close', t: 10 },
  { label: 'P5', kind: 'open', t: 10 },
  { label: 'P5', kind: 'close', t: 13 },
  { label: 'Z', kind: 'open', t: 14 },
  { label: 'Z', kind: 'close', t: 14 },
];

/** 交互实验台的默认文本。 */
export const DEFAULT_CUSTOM_TEXT = [
  '# 每行一条半开区间，例如 [0,7)',
  '[0,7)',
  '[3,8)',
  '[8,10)',
  '[12,12)',
].join('\n');
