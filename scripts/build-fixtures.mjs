#!/usr/bin/env node
// 从 src/core/fixture-plan.js 的唯一计划重新生成 data/ 下全部合成样例。
// 用法：node scripts/build-fixtures.mjs
// 零依赖、不联网；生成结果应与仓库中提交的 data/ 文件语义一致。

import { writeFile, mkdir } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { buildPlan, JIA_SOURCE, YI_SOURCE, UNIT_BYTE_SIZE } from '../src/core/fixture-plan.js';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const DATA_DIR = join(ROOT, 'data');

function utf8Bytes(text) {
  return Buffer.byteLength(text, 'utf8');
}

async function main() {
  const plan = buildPlan();

  if (utf8Bytes(JIA_SOURCE) !== UNIT_BYTE_SIZE) {
    throw new Error(`jia.js 应为 ${UNIT_BYTE_SIZE} 字节，实际 ${utf8Bytes(JIA_SOURCE)}`);
  }
  if (utf8Bytes(YI_SOURCE) !== UNIT_BYTE_SIZE) {
    throw new Error(`yi.js 应为 ${UNIT_BYTE_SIZE} 字节，实际 ${utf8Bytes(YI_SOURCE)}`);
  }
  const physicalLines = plan.bundle.split('\n').length;
  if (plan.bundle.includes('\n') || plan.bundle.includes('\r')) {
    throw new Error('bundle.js 的代码体必须是同一物理行（不含换行）');
  }
  console.log(`[build] jia.js ${utf8Bytes(JIA_SOURCE)}B / yi.js ${utf8Bytes(YI_SOURCE)}B`);
  console.log(`[build] bundle.js 单行 ${plan.bundle.length} 字符 / ${plan.segments.length} segments`);
  console.log(`[build] 无原稿区间 ${plan.noOriginalRanges.length} 段`);

  await mkdir(DATA_DIR, { recursive: true });
  await writeFile(join(DATA_DIR, 'jia.js'), JIA_SOURCE, 'utf8');
  await writeFile(join(DATA_DIR, 'yi.js'), YI_SOURCE, 'utf8');
  await writeFile(join(DATA_DIR, 'bundle.js'), `${plan.bundle}\n`, 'utf8');
  await writeFile(
    join(DATA_DIR, 'bundle.js.map'),
    `${JSON.stringify(plan.sourceMap, null, 2)}\n`,
    'utf8',
  );
  await writeFile(
    join(DATA_DIR, 'manifest.json'),
    `${JSON.stringify(plan.manifest, null, 2)}\n`,
    'utf8',
  );
  console.log('[build] 已写入 data/{jia.js,yi.js,bundle.js,bundle.js.map,manifest.json}');
}

main().catch((error) => {
  console.error('[build] 失败：', error);
  process.exitCode = 1;
});
