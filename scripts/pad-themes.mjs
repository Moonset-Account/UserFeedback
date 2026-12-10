// 一次性构建脚本：把两份主题包填充到发布镜像的固定规格（每份恰好 6 KiB）。
import { readFileSync, writeFileSync } from 'node:fs';

const TARGET = 6144; // 6 KiB，发布镜像每份主题包的固定槽位
for (const name of ['light', 'dark']) {
  const path = `site/themes/${name}.css`;
  let css = readFileSync(path, 'utf8');
  const current = Buffer.byteLength(css);
  if (current === TARGET) {
    console.log(path, current, 'bytes (already at slot size, skipped)');
    continue;
  }
  if (current > TARGET) throw new Error(`${path} 已 ${current}B，超过 ${TARGET}B`);
  const note = '/* mirror padding: fixed 6 KiB package slot ';
  const fill = TARGET - current - note.length - 2; // 2 字节留给注释收尾
  css += note + '-'.repeat(fill) + '*/';
  writeFileSync(path, css);
  console.log(path, Buffer.byteLength(readFileSync(path)), 'bytes');
}
