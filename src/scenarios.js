// 合成输入与交付计划。全部数据本地生成，不联网、不读外部文件。

export const SAMPLE_TEXT = [
  '字幕流测试：café 与组合音 näive 都要保持连续完整。',
  '表情 \u{1F600}\u{1F44D} 与 ZWJ 序列 \u{1F468}\u{200D}\u{1F4BB} 会跨块到达。',
  'ASCII mixed 0123456789，再补一段足够长的文本用于 32/45 段回放：',
  'alpha beta gamma é́ \u{1F680}\u{1F525} delta epsilon zeta eta theta。',
  '结尾再放四字节 \u{1F9E0} 与记号 ề 收尾。'
].join('');

export function mulberry32(seed) {
  let a = seed >>> 0;
  return function rng() {
    a |= 0;
    a = (a + 0x6D2B79F5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const EMOJIS = ['\u{1F600}', '\u{1F44D}', '\u{1F9E0}', '\u{1F680}', '\u{1F525}'];
const MARKS = ['̀', '́', '̂', '̈'];
const CJK = '字幕流测试连续完整字符偏移重传缺口表情组合音标结尾';

/** 生成混合 ASCII / CJK / 组合音标 / 四字节表情的合成文本 */
export function buildText(codePoints, rng) {
  let out = '';
  let n = 0;
  while (n < codePoints) {
    const r = rng();
    if (r < 0.45) {
      out += String.fromCharCode(0x61 + Math.floor(rng() * 26));
    } else if (r < 0.7) {
      out += CJK[Math.floor(rng() * CJK.length)];
    } else if (r < 0.85) {
      out += ('aeiou'[Math.floor(rng() * 5)]) + MARKS[Math.floor(rng() * MARKS.length)];
      n++; // 记号本身也算一个码点
    } else {
      out += EMOJIS[Math.floor(rng() * EMOJIS.length)];
    }
    n++;
  }
  return out;
}

/** 把字节流切成 count 个片段（切点随机、确定性） */
export function splitIntoSegments(data, count, rng) {
  if (count > data.length) throw new Error('not enough bytes for that many segments');
  const positions = new Set();
  while (positions.size < count - 1) {
    positions.add(1 + Math.floor(rng() * (data.length - 1)));
  }
  const cuts = [0, ...[...positions].sort((a, b) => a - b), data.length];
  return cuts.slice(0, -1).map((start, i) => ({
    offset: start,
    bytes: data.subarray(start, cuts[i + 1]),
    index: i,
  }));
}

/**
 * 交付计划器。
 * 约束（题面）：缺口最多 6 字节 —— 只允许“下一段”（长度 ≤6）被延后，
 * 且补齐之后才允许产生下一个缺口；重传只产生重复字节，不增加唯一缓存。
 * 因此待发布唯一字节 = 至多一个缺口片段(≤6) + 不完整尾(≤3)，峰值天然 ≤9 ≤12。
 */
export function planDeliveries(segments, { seed = 1, reorderRate = 0.4, dupRate = 0.3 } = {}) {
  const rng = mulberry32(seed);
  const steps = [];
  let i = 0;
  let sawReorder = false;
  let sawDup = false;
  let sawPrefix = false;

  while (i < segments.length) {
    const seg = segments[i];
    const canReorder = i + 1 < segments.length && seg.bytes.length <= 6;
    if (canReorder && (!sawReorder || rng() < reorderRate)) {
      // 后半段先到（制造缺口，缺口 = seg 长度 ≤ 6）
      steps.push({ ...segments[i + 1], label: 'back-half-first' });
      sawReorder = true;
      // 前半段的前缀先重传一次（命中连续区，可能成为不完整尾）
      if (!sawPrefix || (rng() < 0.5 && seg.bytes.length >= 2)) {
        steps.push({
          offset: seg.offset,
          bytes: seg.bytes.subarray(0, 1),
          label: 'prefix-retransmit',
        });
        sawPrefix = true;
      }
      // 前半段补达（与前缀、缓存片段发生重叠去重）
      steps.push({ ...seg, label: 'front-fill' });
      // 整个前半段再重传一次：重复区不能再次发布
      if (!sawDup || rng() < dupRate) {
        steps.push({ ...seg, label: 'duplicate-retransmit' });
        sawDup = true;
      }
      i += 2;
      continue;
    }
    steps.push({ ...seg, label: 'in-order' });
    if (rng() < dupRate) {
      steps.push({ ...seg, label: 'duplicate-retransmit' });
      sawDup = true;
    }
    i++;
  }
  return { steps, sawReorder, sawDup, sawPrefix };
}

/** 顺序交付（正常路径），可附带随机整段重传 */
export function planInOrder(segments, { seed = 7, dupRate = 0.25 } = {}) {
  const rng = mulberry32(seed);
  const steps = [];
  let sawDup = false;
  for (const seg of segments) {
    steps.push({ ...seg, label: 'in-order' });
    if (!sawDup || rng() < dupRate) {
      steps.push({ ...seg, label: 'duplicate-retransmit' });
      sawDup = true;
    }
  }
  return { steps, sawReorder: false, sawDup, sawPrefix: false };
}

const H = (hex) => Uint8Array.from(hex.split(' ').map((s) => parseInt(s, 16)));

/**
 * 手工边界场景。每个场景给出确定的交付步骤与断言要点。
 * 字节布局均在注释中标明。
 */
export function handcraftedScenarios() {
  return [
    {
      id: 'B1-back-half-first-emoji',
      // 'A' + U+1F600(F0 9F 98 80) + 'B'，共 6 字节
      full: 'A\u{1F600}B',
      steps: [
        { offset: 4, bytes: H('42'), label: '后半段先到' },
        { offset: 0, bytes: H('41 F0'), label: '前半段前缀重传' },
        { offset: 2, bytes: H('9F 98'), label: '前半段补达（表情仍缺 1 字节）' },
        { offset: 2, bytes: H('9F 98'), label: '重复区重传' },
        { offset: 0, bytes: H('41 F0 9F 98 80 42'), label: '整段重传' },
      ],
      expectDuplicateBytes: 8,
    },
    {
      id: 'B2-combining-mark-split',
      // 'na' + U+0308(CC 88) + 'ive'，共 7 字节；记号两字节被切开
      full: 'näive',
      steps: [
        { offset: 3, bytes: H('88'), label: '记号后半字节先到' },
        { offset: 0, bytes: H('6E 61 CC'), label: '前缀到达，CC 成为不完整尾' },
        { offset: 4, bytes: H('69 76 65'), label: '剩余正文' },
      ],
      expectDuplicateBytes: 0,
    },
    {
      id: 'B3-gap-exactly-six',
      // 两个四字节表情，共 8 字节；缺口恰为 6
      full: '\u{1F600}\u{1F44D}',
      steps: [
        { offset: 6, bytes: H('9F 8D'), label: '先到尾部 2 字节，缺口=6' },
        { offset: 0, bytes: H('F0 9F 98 80 F0 9F'), label: '前 6 字节补达' },
      ],
      expectGap: 6,
      expectDuplicateBytes: 0,
    },
    {
      id: 'B4-close-incomplete-tail-once',
      // 'xy' + U+1F600 的前两字节，关闭时残缺尾只替换一次
      full: 'xy\u{1F600}',
      truncateBytes: 2, // 只投递完整流的前 4 字节（'xy' + F0 9F）
      steps: [
        { offset: 0, bytes: H('78 79 F0 9F'), label: '残缺尾保持连接' },
      ],
      expectAfterClose: 'xy�',
      expectDuplicateBytes: 0,
    },
    {
      id: 'B5-clean-close',
      full: 'hello',
      steps: [{ offset: 0, bytes: H('68 65 6C 6C 6F'), label: '一次到齐' }],
      expectAfterClose: 'hello',
      expectDuplicateBytes: 0,
    },
    {
      id: 'B6-empty-ingest',
      full: 'Z',
      steps: [
        { offset: 0, bytes: new Uint8Array(0), label: '空片段' },
        { offset: 0, bytes: H('5A'), label: '正文' },
        { offset: 3, bytes: new Uint8Array(0), label: '远端空片段' },
      ],
      expectDuplicateBytes: 0,
    },
    {
      id: 'B7-retransmit-overlaps-cached',
      // 8 字节 ASCII；重传片段覆盖缺口缓存中的旧片段
      full: 'ABCDEFGH',
      steps: [
        { offset: 6, bytes: H('47 48'), label: 'GH 先缓存' },
        { offset: 4, bytes: H('45 46 47 48'), label: 'EFGH 重传，覆盖旧缓存' },
        { offset: 0, bytes: H('41 42 43 44'), label: 'ABCD 补齐' },
      ],
      expectDuplicateBytes: 2,
    },
    {
      id: 'B8-conflicting-retransmit-throws',
      full: 'ABCD',
      steps: [
        { offset: 0, bytes: H('41 42 43 44'), label: '原始投递' },
        { offset: 1, bytes: H('58'), label: '同偏移不同字节，必须报错', conflict: true },
      ],
      expectDuplicateBytes: 0,
    },
    {
      id: 'B9-ingest-after-close-throws',
      full: 'Q',
      steps: [
        { offset: 0, bytes: H('51'), label: '正文' },
      ],
      closeBeforeExtra: true,
      extra: { offset: 0, bytes: H('52') },
      expectDuplicateBytes: 0,
    },
    {
      id: 'B10-held-plus-pending-peak',
      // 表情(4) + 6 个 ASCII；held 3 字节与 6 字节缺口缓存同时存在，唯一峰值 9
      full: '\u{1F600}abcdef',
      steps: [
        { offset: 6, bytes: H('61 62 63 64 65 66'), label: '后 6 字节先缓存' },
        { offset: 0, bytes: H('F0 9F 98'), label: '表情前 3 字节：held=3' },
        { offset: 3, bytes: H('80'), label: '末字节补齐并级联' },
      ],
      expectPendingPeak: 9,
      expectDuplicateBytes: 0,
    },
  ];
}
