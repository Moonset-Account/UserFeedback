// scripts/generate-data.mjs
// 确定性合成数据生成器（无随机数、无外部内容）。
// 运行: node scripts/generate-data.mjs
// 产物: data/sample.js —— 浏览器 <script> 与 Node 测试共用。
import { writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const outPath = join(here, '..', 'data', 'sample.js');

// ---- 获准公开的正文（两条根引用：fn-1、fn-2）----
const paragraphs = [
  {
    id: 'p-1',
    segments: [
      { type: 'text', text: '本研究在获准公开的引言中概述了数据采集流程' },
      { type: 'ref', footnoteId: 'fn-1' },
      { type: 'text', text: '，并对样本口径作了初步界定' },
      { type: 'ref', footnoteId: 'fn-2' },
      { type: 'text', text: '。' },
    ],
  },
  {
    id: 'p-2',
    segments: [
      { type: 'text', text: '方法部分再次引用同一口径说明' },
      { type: 'ref', footnoteId: 'fn-1' },
      { type: 'text', text: '，并补充了误差讨论' },
      { type: 'ref', footnoteId: 'fn-4' },
      { type: 'text', text: '；另有一处指向已不存在的脚注' },
      { type: 'ref', footnoteId: 'fn-999' },
      { type: 'text', text: '。' },
    ],
  },
  {
    id: 'p-3',
    segments: [
      { type: 'text', text: '结论中第三次回到链上的自环脚注' },
      { type: 'ref', footnoteId: 'fn-5' },
      { type: 'text', text: '，同一脚注在同段再次出现' },
      { type: 'ref', footnoteId: 'fn-5' },
      { type: 'text', text: '，导出时脚注区仍只保留一次。' },
    ],
  },
];

// ---- 获准链上的公开脚注（互引、回指、自环、悬空、跨链触达未公开）----
const publicFootnotes = [
  {
    id: 'fn-1',
    visibility: 'public',
    chapter: '引言',
    body: '公开脚注一：数据采集于本地合成环境，无外部来源。',
    refs: ['fn-2'], // 链向脚注二
  },
  {
    id: 'fn-2',
    visibility: 'public',
    chapter: '引言',
    body: '公开脚注二：样本口径与脚注一一致，并回指脚注一形成引用环。',
    refs: ['fn-1', 'fn-3'], // 互相指回 + 链向脚注三
  },
  {
    id: 'fn-3',
    visibility: 'public',
    chapter: '方法',
    body: '公开脚注三：链上中间节点，引用脚注四与一处未公开脚注（防御性最小化场景）。',
    refs: ['fn-4', 'fn-100'],
  },
  {
    id: 'fn-4',
    visibility: 'public',
    chapter: '方法',
    body: '公开脚注四：误差区间按本地计算结果给出，悬空引用 fn-999 不影响图遍历终止。',
    refs: ['fn-999'],
  },
  {
    id: 'fn-5',
    visibility: 'public',
    chapter: '结论',
    body: '公开脚注五：自环脚注，重复引用时脚注区只保留一次。',
    refs: ['fn-5'],
  },
  // 公开但对根不可达的“孤儿脚注”——标签是 public 也必须剔除。
  {
    id: 'fn-90',
    visibility: 'public',
    chapter: '附录',
    body: '公开孤儿脚注 A：无任何获准链可达，导出时不得出现。',
    refs: [],
  },
  {
    id: 'fn-91',
    visibility: 'public',
    chapter: '附录',
    body: '公开孤儿脚注 B：仅与另一条孤儿脚注互引。',
    refs: ['fn-90'],
  },
];

// ---- 未公开章节残留脚注：原 32 条 + 扩容 13 条 = 45 条，均不可达 ----
const privateFootnotes = [];
// 原始 32 条：fn-100 .. fn-131（其中 fn-100 被获准链 fn-3 触达，用于告警测试）
for (let i = 0; i < 32; i += 1) {
  const n = 100 + i;
  privateFootnotes.push({
    id: `fn-${n}`,
    visibility: 'private',
    chapter: '未公开章节',
    body: `未公开脚注 ${n}：内部评审残留内容，编号 ${n}，严禁随公开文档带出。`,
    // 未公开簇内部互相引用，验证私有簇整体不可达时不会泄漏进导出。
    refs: i > 0 ? [`fn-${n - 1}`] : [],
  });
}
// 扩容 13 条：fn-132 .. fn-144
for (let i = 0; i < 13; i += 1) {
  const n = 132 + i;
  privateFootnotes.push({
    id: `fn-${n}`,
    visibility: 'private',
    chapter: '未公开章节（扩容）',
    body: `未公开脚注 ${n}：扩容批次内部内容，编号 ${n}，严禁随公开文档带出。`,
    refs: [`fn-${n - 1}`],
  });
}

// 防御性测试专用：畸形/重复数据（分析器应告警并跳过，不得抛异常）。
const malformedFootnotes = [
  { id: 'fn-200', visibility: 'private', chapter: '未公开章节', body: '重复标识，应被跳过。', refs: [] },
  { id: 'fn-200', visibility: 'private', chapter: '未公开章节', body: '重复标识的第二条，应被跳过。', refs: [] },
  { id: 'not-a-valid-id', visibility: 'public', chapter: '?', body: '非法标识，应被跳过。', refs: [] },
  null,
  { id: 'fn-201', visibility: 'private', chapter: '未公开章节', body: '含非法引用目标。', refs: ['javascript:alert(1)', 'fn-101'] },
];

const doc = {
  title: '获准公开文章（本地合成样例）',
  generatedBy: 'scripts/generate-data.mjs（确定性生成，无随机数）',
  privateFootnoteSpec: '未公开脚注 45 条 = 原始 32 条(fn-100..fn-131) + 扩容 13 条(fn-132..fn-144)',
  paragraphs,
  footnotes: [...publicFootnotes, ...privateFootnotes, ...malformedFootnotes],
};

const banner = '// 本文件由 scripts/generate-data.mjs 确定性生成，请勿手工编辑。\n';
const content = `${banner}// 浏览器全局: window.SAMPLE_DOC；Node: export default。\nconst SAMPLE_DOC = ${JSON.stringify(doc, null, 2)};\n\nif (typeof window !== 'undefined') { window.SAMPLE_DOC = SAMPLE_DOC; }\nexport default SAMPLE_DOC;\n`;
writeFileSync(outPath, content, 'utf8');

const privateCount = privateFootnotes.length;
const total = publicFootnotes.length + privateFootnotes.length + malformedFootnotes.length;
console.log(`written ${outPath}`);
console.log(`private footnotes: ${privateCount} (expect 45)`);
console.log(`total footnote entries: ${total} (含 2 条公开孤儿 + 3 条畸形/重复条目)`);
