// 校对核心纯逻辑：浏览器（模块 Worker / 主线程）与 Node 单测共用同一份。
// 全部为无副作用纯函数，Worker 内可直接 import。

export const DICT_SIZE = 8192;          // 冷词库 8192 词
export const ROUND_SIZE = 2048;         // 每轮 2048 条字幕
export const BASE_STEP = 17;
export const BASE_OFFSET = 7937;

// 预组字符 é（单码位 U+00E9）与等价组合序列 e + U+0301
export const PRECOMPOSED_E_ACUTE = 'é';
export const COMBINING_E_ACUTE = 'é';

const RADIX = 10;

/**
 * 词库第 i 项：“词” + 十进制 i + e 与组合重音（NFC/NFD 两种形态各生成一次）。
 * @param {number} i 词表索引 0..8191
 * @param {'nfc'|'nfd'} form
 */
export function makeWord(i, form) {
  const accent = form === 'nfc' ? PRECOMPOSED_E_ACUTE : COMBINING_E_ACUTE;
  return '词' + i.toString(RADIX) + accent;
}

/**
 * 字幕词尾使用预组字符 é 的同形词条（字幕侧始终预组）。
 */
export function makeSubtitleWord(i) {
  return makeWord(i, 'nfc');
}

/**
 * 构建冷词库。同一逻辑词条同时收录 NFC 与 NFD 两种形态，
 * 两种形态经归一化后指向同一编号，保证组合字符与预组字符等价命中。
 */
export function buildDictionary() {
  const entries = new Array(DICT_SIZE * 2);
  for (let i = 0; i < DICT_SIZE; i++) {
    entries[i * 2] = [makeWord(i, 'nfc'), i];
    entries[i * 2 + 1] = [makeWord(i, 'nfd'), i];
  }
  return entries;
}

/**
 * 一轮字幕的词库索引：(7937 + j×17 + 轮次偏移) mod 8192，j = 0..2047。
 */
export function roundIndex(j, roundOffset) {
  return (BASE_OFFSET + j * BASE_STEP + roundOffset) % DICT_SIZE;
}

/**
 * 生成一轮 2048 条合成字幕（词尾均为预组 é）。
 */
export function buildRound(roundOffset) {
  const words = new Array(ROUND_SIZE);
  for (let j = 0; j < ROUND_SIZE; j++) {
    words[j] = makeSubtitleWord(roundIndex(j, roundOffset));
  }
  return words;
}

/**
 * Unicode 等价归一化：NFC 后 NFD 与 NFC 两种形态落到同一字符串。
 * 词库与字幕两侧都归一化，组合序列与预组字符因此命中同一词条。
 */
export function normalizeWord(word) {
  return word.normalize('NFC');
}

/**
 * 以归一化为键构建查找表（在 Worker 内构建，主线程零成本）。
 * @returns {Map<string, number>}
 */
export function buildLookup(entries = buildDictionary()) {
  const lookup = new Map();
  for (const [word, id] of entries) {
    lookup.set(normalizeWord(word), id);
  }
  return lookup;
}

/**
 * 逐句命中词条编号；未命中返回 -1，不丢弃位置，保证结果与字幕逐条对齐。
 */
export function matchRound(words, lookup) {
  const hits = new Array(words.length);
  for (let j = 0; j < words.length; j++) {
    const id = lookup.get(normalizeWord(words[j]));
    hits[j] = id === undefined ? -1 : id;
  }
  return hits;
}

/**
 * 合成一次修订推送（测试与演示用）。
 * form 为 nfd 时整轮词尾换成 e+组合重音，用于验证与预组字符等价命中。
 */
export function makeRevision(seq, roundOffset, form = 'nfc') {
  const words = new Array(ROUND_SIZE);
  for (let j = 0; j < ROUND_SIZE; j++) {
    words[j] = makeWord(roundIndex(j, roundOffset), form);
  }
  return { seq, roundOffset, form, words };
}

/**
 * 制作席修订状态机（纯函数，便于单测“只显示最新修订”）。
 * state: { busy:boolean, currentSeq:number, pending:object|null, renderedSeq:number, dropped:number }
 * 收到旧序号修订直接忽略；忙碌时新修订覆盖待处理槽，旧待处理修订计入 dropped。
 */
export function applyRevision(state, revision) {
  if (revision.seq <= state.renderedSeq) return state;
  if (state.busy) {
    const dropped = state.dropped + (state.pending ? 1 : 0);
    return { ...state, pending: revision, dropped };
  }
  return { ...state, busy: true, currentSeq: revision.seq, pending: null };
}

/**
 * 一版匹配结果返回后的状态迁移。
 * 过期结果（seq 小于等于已完成序号）不触发渲染；
 * 若已有更新修订在排队，本版也不渲染（面板只允许出现最新修订的命中），直接续跑。
 * 返回 superseded 标记供 UI 层跳过本次 DOM 渲染。
 */
export function completeRevision(state, seq) {
  if (seq <= state.renderedSeq) {
    // 过期结果：若有待处理修订则续跑并刷新工作序号，否则回到空闲
    if (state.pending) {
      const next = state.pending;
      return {
        state: { busy: true, currentSeq: next.seq, pending: null, renderedSeq: state.renderedSeq, dropped: state.dropped },
        render: null,
        superseded: true,
        next
      };
    }
    return { state: { ...state, busy: false, currentSeq: 0 }, render: null, superseded: true, next: null };
  }
  if (state.pending && state.pending.seq > seq) {
    const next = state.pending;
    return {
      state: { busy: true, currentSeq: next.seq, pending: null, renderedSeq: seq, dropped: state.dropped },
      render: null,
      superseded: true,
      next
    };
  }
  return {
    state: { busy: false, currentSeq: 0, pending: null, renderedSeq: seq, dropped: state.dropped },
    render: seq,
    superseded: false,
    next: null
  };
}

export const initialRevisionState = Object.freeze({
  busy: false,
  currentSeq: 0,
  pending: null,
  renderedSeq: 0,
  dropped: 0
});
