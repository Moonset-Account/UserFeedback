/**
 * data.js —— 合成输入数据（全部本地生成，无外部请求）。
 * - 32 组纸样，每组 = 1 个标题 + 1~6 条正文；
 * - 两种版宽（只在二者之间切换）；
 * - 每页可用高度数组，保证 80 个取值两两不同，覆盖“每页高度不同”。
 */

export const WIDTHS = [
  { id: 'wide', label: '标准版宽 720px', value: 720 },
  { id: 'narrow', label: '缩窄版宽 480px', value: 480 },
];

export const GROUP_COUNT = 32;

// 确定性 PRNG，保证测试可复现。
export function mulberry32(seed) {
  let a = seed >>> 0;
  return function rnd() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const TOPIC_WORDS = [
  '领片', '袖窿', '门襟', '省道', '褶裥', '驳头', '下摆', '侧缝',
  '贴袋', '腰头', '克夫', '育克', '开衩', '里布', '衬布', '明线',
];
const BODY_FRAGMENTS = [
  '纸样预览需要在真实排版后取得段落高度，任何预估值都不能代替浏览器布局结果。',
  '缩窄版心会改变换行次数，同一段落的高度随之变化，因此换宽后必须重新测量并重新分页。',
  '标题至少要和下一条正文同页，分页器把两者视为不可拆分的整体一起换页。',
  '每页可用高度互不相同，分页比较必须逐页使用该页自己的高度。',
  '块不允许跨页拆分，整块放不下当前页时整体移动到下一页。',
  '测量过程先批量写入测量宿主，再批量读取高度，使每次版宽测量只触发一次浏览器布局。',
  '纯数值分页不触碰 DOM，无论段落与页数多少都不会产生额外布局。',
];

export function generateGroups(seed = 20261209) {
  const rnd = mulberry32(seed);
  const groups = [];
  for (let g = 0; g < GROUP_COUNT; g++) {
    const topic = TOPIC_WORDS[g % TOPIC_WORDS.length];
    const paraCount = 1 + Math.floor(rnd() * 6); // 1..6 条正文
    const paragraphs = [];
    for (let p = 0; p < paraCount; p++) {
      const frag = BODY_FRAGMENTS[Math.floor(rnd() * BODY_FRAGMENTS.length)];
      // 句长随机化，让不同版宽下换行与高度确实不同。
      const repeat = 1 + Math.floor(rnd() * 3);
      paragraphs.push(`${g + 1}-${p + 1} ${topic}：${frag.repeat(repeat)}`);
    }
    groups.push({
      id: `g${String(g + 1).padStart(2, '0')}`,
      title: `第 ${g + 1} 组纸样 · ${topic}`,
      paragraphs,
    });
  }
  return groups;
}

/** 把组数据展开为分页块：标题块 keepWithNext=true，正文块紧随其后。 */
export function flattenGroups(groups) {
  const blocks = [];
  groups.forEach((g) => {
    blocks.push({ id: `${g.id}-h`, groupId: g.id, type: 'heading', text: g.title, height: 0, keepWithNext: true });
    g.paragraphs.forEach((text, i) => {
      blocks.push({ id: `${g.id}-p${i + 1}`, groupId: g.id, type: 'body', text, height: 0, keepWithNext: false });
    });
  });
  return blocks;
}

/**
 * 80 个两两不同的每页可用高度（260~740 之间的整数），
 * 数量远多于 32 组内容在任一版宽下的实际页数。
 */
export function generatePageHeights(seed = 49534) {
  const rnd = mulberry32(seed);
  const heights = [];
  const used = new Set();
  while (heights.length < 80) {
    const h = 260 + Math.floor(rnd() * 481); // 260..740
    if (!used.has(h)) {
      used.add(h);
      heights.push(h);
    }
  }
  return heights;
}
