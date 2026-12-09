/*
 * core.mjs —— 主校样页与副页共享的存储协议（无 DOM 依赖，可被浏览器与 Node 共用）
 *
 * 题面约束：
 * 1. 编辑期间不写 localStorage。草稿只存在内存里，因此副页收不到任何存储事件。
 * 2. 每次“确认”只针对最终值与“上次已确认值”不同的标记写一次 setItem / removeItem。
 * 3. 值写完之后再写“确认结束标记”（proof:confirm），该标记单独计数，不计入“实际更改事件”。
 * 4. 空串或纯空白视为“缺席”，用 removeItem 表达（副页收到 newValue === null 的事件）。
 */

export const MARKER_A_KEY = 'proof:marker:A';
export const MARKER_B_KEY = 'proof:marker:B';
export const CONFIRM_KEY = 'proof:confirm';

export const VALUE_KEYS = Object.freeze([MARKER_A_KEY, MARKER_B_KEY]);

/** 把一个草稿文本规范化为“已确认值”：null 表示缺席；首尾空白不参与比较。 */
export function normalizeMarker(raw) {
  if (raw === null || raw === undefined) return null;
  const text = String(raw).replace(/\r\n?/g, '\n').trim();
  return text === '' ? null : text;
}

/** 读共享存储中的已确认值。字符串一律取自 storage，不存在即 null。 */
export function readCommitted(area) {
  return { a: area.getItem(MARKER_A_KEY), b: area.getItem(MARKER_B_KEY) };
}

export function parseConfirmRecord(raw) {
  if (raw === null || raw === undefined || raw === '') return null;
  try {
    const value = JSON.parse(raw);
    if (value && typeof value === 'object' && Number.isInteger(value.round)) return value;
  } catch {
    /* 非本协议写出的内容，按“无确认记录”处理 */
  }
  return null;
}

export function readConfirmRecord(area) {
  return parseConfirmRecord(area.getItem(CONFIRM_KEY));
}

/**
 * 计算本轮确认需要写的值操作：只包含与上次已确认值不同的标记。
 * 最多 2 条（A、B 各一条），没有变化则为空。
 */
export function planCommit(committed, next) {
  const ops = [];
  if (committed.a !== next.a) ops.push({ key: MARKER_A_KEY, value: next.a });
  if (committed.b !== next.b) ops.push({ key: MARKER_B_KEY, value: next.b });
  return ops;
}

export function makeTxId() {
  const c = globalThis.crypto;
  if (c && typeof c.randomUUID === 'function') return c.randomUUID();
  return `tx-${Math.random().toString(36).slice(2, 10)}-${Date.now().toString(36)}`;
}

/**
 * 执行一次确认：值得变更一次写一个标记，最后写确认结束标记。
 * 返回本次真实发生的写入数，供页面展示与测试断言。
 */
export function commitRound({ storage, committed, next, round, clock = () => Date.now(), txId = makeTxId() }) {
  const ops = planCommit(committed, next);
  for (const op of ops) {
    if (op.value === null) storage.removeItem(op.key);
    else storage.setItem(op.key, op.value);
  }
  const record = {
    kind: 'round-confirmed',
    round,
    at: clock(),
    txId,
    changed: ops.map((op) => op.key),
    valueChanges: ops.length,
  };
  storage.setItem(CONFIRM_KEY, JSON.stringify(record));
  return { ops, record, valueWrites: ops.length, markerWrites: 1 };
}

/** 把一个 StorageEvent（或其等价结构）归类。 */
export function classifyStorageEvent(event) {
  if (!event || typeof event !== 'object') return 'ignore';
  const key = event.key;
  if (key === null || key === undefined) return 'reset';
  if (key === MARKER_A_KEY || key === MARKER_B_KEY) return 'value';
  if (key === CONFIRM_KEY) return 'confirm';
  return 'other';
}

/**
 * 测试/自检用：给 storage 加写入探针，记录每一次 setItem / removeItem。
 * 页面运行时仍写入真实 localStorage，探针只旁路记录。
 */
export function spyStorage(area) {
  const writes = [];
  const storage = {
    getItem: (key) => area.getItem(key),
    setItem: (key, value) => {
      writes.push({ op: 'setItem', key, value });
      area.setItem(key, value);
    },
    removeItem: (key) => {
      writes.push({ op: 'removeItem', key });
      area.removeItem(key);
    },
  };
  return {
    storage,
    writes,
    reset() {
      writes.length = 0;
    },
  };
}
