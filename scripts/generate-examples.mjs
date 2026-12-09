// =============================================================================
// scripts/generate-examples.mjs —— 用与页面完全相同的核心逻辑生成两份公开下载样例
// 输出：examples/japanese-reader-plain.txt
//       examples/japanese-reader-ruby-fragment.html
// 这些文件是“公开授权后”的产物，可直接打开 / 文本比对；内部音表内容不会出现在其中。
// 运行：node scripts/generate-examples.mjs   （或 npm run examples）
// =============================================================================

import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { SAMPLE_DATA } from '../src/data/sample.js';
import { buildExportPayloads, buildPlan, collectInternalOnlyStrings } from '../src/ruby/core.js';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const examplesDir = resolve(ROOT, 'examples');
mkdirSync(examplesDir, { recursive: true });

const plan = buildPlan(SAMPLE_DATA);
if (!plan.ok) {
  console.error('样例数据校验失败：');
  for (const error of plan.errors) console.error(` - [${error.code}] ${error.message}`);
  process.exit(1);
}

const payloads = buildExportPayloads(plan);

// 生成前再做一次最小化自检，避免把内部串写进样例产物。
const forbidden = collectInternalOnlyStrings(SAMPLE_DATA);
const leaked = forbidden.filter((s) => payloads.html.content.includes(s) || payloads.txt.content.includes(s));
if (leaked.length > 0) {
  console.error('生成中止：公开产物中检出内部专用串：', leaked);
  process.exit(1);
}

writeFileSync(resolve(examplesDir, payloads.txt.filename), payloads.txt.content, 'utf8');
writeFileSync(resolve(examplesDir, payloads.html.filename), payloads.html.content, 'utf8');

console.log('已生成公开下载样例：');
console.log(` - examples/${payloads.txt.filename}（${payloads.txt.content.length} 字符，${plan.stats.readingUnits} 个半角括号读音组）`);
console.log(` - examples/${payloads.html.filename}（${payloads.html.content.length} 字符，<ruby> ${plan.stats.rubyTags} 个 / <rt> ${plan.stats.rtTags} 个）`);
console.log(`元素计数：#reader 后代 ${plan.stats.readerDescendantElements}（上限 128）；片段开标签 69（含根节点）。`);
