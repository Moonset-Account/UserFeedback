// 全部为合成数据，不对应任何真实人员、文档或站点；仅用于本地功能核验。
//
// 背景模拟：编辑页最初装的是“内部底稿”，编辑已获准把 24 个框替换为同一校样
// （APPROVED_PROOF）。下载的公开片段里绝不能再出现任何底稿标记。

export const BOX_COUNT = 24;

const INTERNAL_MARKER = '【内部底稿·禁止公开】';

// 每条内部底稿都带可被测试检索的机密标记，验证公开片段源码中零残留。
export const INTERNAL_DRAFTS = Array.from({ length: BOX_COUNT }, (_, i) =>
  `${INTERNAL_MARKER} 第${i + 1}框\n` +
  `机密待定稿 SECRET-${1000 + i}\n` +
  '请勿随公开片段流出'
);

// 公开片段中禁止出现的底稿标记词表（测试做数据最小化核验用）。
export const INTERNAL_MARKERS = [
  INTERNAL_MARKER,
  '机密待定稿',
  'SECRET-',
  '请勿随公开片段流出',
];

// 获准公开的同一校样，刻意覆盖全部边界：
//   首行本来就是空行        -> 第一个字符是 \n
//   字面 & 与字面 <         -> 必须转义但复制/取值仍为原字符
//   连续空格                -> "<  " 两个连续空格，文本框默认 pre-wrap 会保留
//   表情（4 字节 UTF-8）    -> 😀
//   末尾换行（末行为空行）  -> 最后一个字符也是 \n
export const APPROVED_PROOF = '\n& <  😀\n';

// 题面：24 个框是同一校样。
export const APPROVED_TEXTS = Array.from(
  { length: BOX_COUNT },
  () => APPROVED_PROOF
);
