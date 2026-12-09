// 交错展签流：二三十张展签按“两厅交替 + a/b/c 轮转”的确定性顺序生成。
// 每张展签自带 hall 归属，解析时永远按展签自己的厅取译文，与当前激活的展厅无关。

export const HALLS = [
  {
    id: 'h1',
    code: 'fr-CA',
    index: 1,
    name: '第一展厅',
    frName: 'Salle 1 — Les premiers gestes',
    open: true
  },
  {
    id: 'h2',
    code: 'fr-CA',
    index: 2,
    name: '第二展厅',
    frName: 'Salle 2 — La nouvelle galerie',
    open: true
  },
  {
    id: 'de',
    code: 'de',
    index: 3,
    name: '德语展',
    frName: 'Deutsche Ausstellung',
    open: false
  }
];

export const LABEL_KEYS = ['a', 'b', 'c'];

export const MIN_LABEL_COUNT = 20;
export const MAX_LABEL_COUNT = 30;
export const DEFAULT_LABEL_COUNT = 24;

const hallById = new Map(HALLS.map((hall) => [hall.id, hall]));

export function getHall(id) {
  return hallById.get(id) ?? null;
}

// 严格交错的基础序列：
//   i=0 -> h1/a, i=1 -> h2/a, i=2 -> h1/b, i=3 -> h2/b, i=4 -> h1/c, i=5 -> h2/c, ...
// 每 6 张覆盖全部 6 个（厅 × key）组合；20/24/30 张均落在题面“二三十张”区间。
export function buildLabelStream(count = DEFAULT_LABEL_COUNT) {
  const n = Math.max(0, Math.floor(Number(count) || 0));
  return Array.from({ length: n }, (_, i) => ({
    id: `L${String(i + 1).padStart(2, '0')}`,
    seq: i,
    hall: i % 2 === 0 ? 'h1' : 'h2',
    key: LABEL_KEYS[Math.floor(i / 2) % LABEL_KEYS.length]
  }));
}

// 确定性伪随机（LCG），用于“打乱出场顺序”和测试中的顺序无关性验证。
export function seededRandom(seed) {
  let state = seed >>> 0;
  return () => {
    state = (state * 1664525 + 1013904223) >>> 0;
    return state / 4294967296;
  };
}

export function shuffleLabels(labels, seed = 20261209) {
  const arr = [...labels];
  const random = seededRandom(seed);
  for (let i = arr.length - 1; i > 0; i -= 1) {
    const j = Math.floor(random() * (i + 1));
    [arr[i], arr[j]] = [arr[j], arr[i]];
  }
  return arr.map((label, displayIndex) => ({ ...label, displaySeq: displayIndex }));
}

// 统计序列中各（厅, key）组合的出现次数，测试与页面自检共用。
export function summarizeStream(labels) {
  const combos = new Map();
  const halls = new Set();
  const keys = new Set();
  for (const label of labels) {
    halls.add(label.hall);
    keys.add(label.key);
    const combo = `${label.hall}:${label.key}`;
    combos.set(combo, (combos.get(combo) ?? 0) + 1);
  }
  return {
    count: labels.length,
    halls: [...halls],
    keys: [...keys],
    combos: Object.fromEntries(combos)
  };
}
