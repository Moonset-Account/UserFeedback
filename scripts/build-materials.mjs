#!/usr/bin/env node
/**
 * build-materials.mjs —— 生成两份随题合成的私有符号资料（每份恰好 4096 字节 = 4 KiB）。
 *
 * 仅写入工作区内的 private/ 目录，全部内容为本地合成的符号记录，不含任何真实资料、
 * 凭据或外部数据。重复运行结果幂等（确定性内容 + 固定 '#' 字节填充）。
 *
 * 用法：npm run build:materials  或  node scripts/build-materials.mjs
 */
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const PRIVATE_DIR = join(ROOT, 'private');
export const TARGET_BYTES = 4096;

const RECORDS = {
  old: [
    ['SYM-OLD-0001', '折页锚点1', '列12旧版折页段符号'],
    ['SYM-OLD-0002', '折页折痕2', '折页版面对折位置标记'],
    ['SYM-OLD-0003', '旧版页尾符3', '列24起页尾段旧版符号'],
    ['SYM-OLD-0004', '旧版引导符4', '列0-7无源引导区旧版符号'],
    ['SYM-OLD-0005', '旧版栏线5', '列8-11正文前段栏线符号'],
    ['SYM-OLD-0006', '旧版段标6', '列11左侧最近段定位符号'],
    ['SYM-OLD-0007', '旧版起点符7', '列0引导区起点符号'],
    ['SYM-OLD-0008', '折页内锚8', '列13折页段内符号'],
    ['SYM-OLD-0009', '折页末锚9', '列17折页段最后一列符号'],
    ['SYM-OLD-0010', '旧版版心10', '列18-23正文后段符号'],
    ['SYM-OLD-0011', '旧版后段标11', '列23正文后段末列符号'],
    ['SYM-OLD-0012', '页尾首锚12', '列24页尾段首符号'],
    ['SYM-OLD-0013', '页尾内符13', '列25页尾段符号'],
    ['SYM-OLD-0014', '远列页尾14', '列40开放页尾回落符号'],
    ['SYM-OLD-0015', '极远页尾15', '列999左侧最近段页尾符号'],
    ['SYM-OLD-0016', '无源内符16', '列1无源区内符号'],
    ['SYM-OLD-0017', '折页复访17', '重复列12去重复用符号'],
    ['SYM-OLD-0018', '无源内符18', '列6无源区内符号'],
    ['SYM-OLD-0019', '行位折页19', '行12列12对象位置折页符号'],
    ['SYM-OLD-0020', '旧版备用符号20', '合成槽位'],
    ['SYM-OLD-0021', '旧版备用符号21', '合成槽位'],
    ['SYM-OLD-0022', '旧版备用符号22', '合成槽位'],
    ['SYM-OLD-0023', '旧版备用符号23', '合成槽位'],
    ['SYM-OLD-0024', '旧版备用符号24', '合成槽位'],
  ],
  new: [
    ['SYM-NEW-0001', '印章锚点1', '列12新版印章段符号'],
    ['SYM-NEW-0002', '新版页尾符2', '列30页尾段新版符号'],
    ['SYM-NEW-0003', '新版引导符3', '列7无源引导区边界符号'],
    ['SYM-NEW-0004', '新版栏线4', '列8正文前段栏线符号'],
    ['SYM-NEW-0005', '新版段标5', '列11左侧最近段定位符号'],
    ['SYM-NEW-0006', '新版起点符6', '列0引导区起点符号'],
    ['SYM-NEW-0007', '印章内锚7', '列13印章段内符号'],
    ['SYM-NEW-0008', '印章末锚8', '列17印章段最后一列符号'],
    ['SYM-NEW-0009', '新版版心9', '列18正文后段符号'],
    ['SYM-NEW-0010', '新版后段标10', '列23正文后段末列符号'],
    ['SYM-NEW-0011', '页尾首锚11', '列24页尾段首符号'],
    ['SYM-NEW-0012', '页尾内符12', '列25页尾段符号'],
    ['SYM-NEW-0013', '远列页尾13', '列40开放页尾回落符号'],
    ['SYM-NEW-0014', '极远页尾14', '列999左侧最近段页尾符号'],
    ['SYM-NEW-0015', '无源内符15', '列2无源区内符号'],
    ['SYM-NEW-0016', '印章复访16', '重复列12去重复用符号'],
    ['SYM-NEW-0017', '无源内符17', '列6无源区内符号'],
    ['SYM-NEW-0018', '行串页尾18', '“4:30”行:列位置页尾符号'],
    ['SYM-NEW-0019', '新版备用符号19', '合成槽位'],
    ['SYM-NEW-0020', '新版备用符号20', '合成槽位'],
    ['SYM-NEW-0021', '新版备用符号21', '合成槽位'],
    ['SYM-NEW-0022', '新版备用符号22', '合成槽位'],
    ['SYM-NEW-0023', '新版备用符号23', '合成槽位'],
    ['SYM-NEW-0024', '新版备用符号24', '合成槽位'],
  ],
};

export function buildMaterialBuffer(key, releaseNo) {
  const lines = [
    '# 合成私有符号资料 / SYNTHETIC PRIVATE SYMBOL MATERIAL',
    `# release=${key} releaseNo=${releaseNo} package=main targetBytes=${TARGET_BYTES}`,
    '# scope=local-diagnostic-only reader-must-not-fetch',
    '# 本文件为随题合成数据，仅用于内部诊断台回放与字节最小化核验；非真实凭据或外部资料。',
    ...RECORDS[key].map(([id, label, detail]) => `${id}|${label}|${detail}`),
  ];
  const body = `${lines.join('\n')}\n`;
  const buf = Buffer.from(body, 'utf8');
  if (buf.length > TARGET_BYTES) {
    throw new Error(`${key} 资料正文 ${buf.length} 字节超过 ${TARGET_BYTES}，请减少记录`);
  }
  // 用 '#' 字节填充到精确 4096；填充区是注释行内容，不影响 SYM 记录解析。
  return Buffer.concat([buf, Buffer.alloc(TARGET_BYTES - buf.length, 0x23)]);
}

export function buildAllMaterials() {
  mkdirSync(PRIVATE_DIR, { recursive: true });
  const outputs = [
    ['old', 'PUB-20260115', 'old-main.sym'],
    ['new', 'PUB-20261120', 'new-main.sym'],
  ];
  const written = [];
  for (const [key, releaseNo, file] of outputs) {
    const buf = buildMaterialBuffer(key, releaseNo);
    if (buf.length !== TARGET_BYTES) throw new Error(`${file} 长度 ${buf.length} ≠ ${TARGET_BYTES}`);
    const path = join(PRIVATE_DIR, file);
    writeFileSync(path, buf);
    written.push({ file, bytes: buf.length, path });
    console.log(`wrote private/${file}  ${buf.length} bytes (4 KiB)`);
  }
  console.log('total private body = 8192 bytes <= 8192 B limit');
  return written;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  buildAllMaterials();
}
