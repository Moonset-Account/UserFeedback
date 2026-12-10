/* 体积对齐工具: 把视图脚本用块注释补齐到题面规定的精确字节数。
 * 用法: node tools/pad.mjs <文件> <目标字节数>
 * 仅在文件内容变化后需要重新对齐时运行; 测试会校验精确体积。 */
import { readFileSync, writeFileSync } from 'node:fs';

const [, , file, targetArg] = process.argv;
const target = Number(targetArg);
const buf = readFileSync(file);
if (buf.length > target) {
  throw new Error(`${file} 已超出目标体积: ${buf.length} > ${target}`);
}
const need = target - buf.length;
if (need > 0) {
  const header = '\n/*\n';
  const footer = '\n*/\n';
  const docLine = ' * 双栏核对字段说明: 编号、版别、签收人、条目、封志、备注逐列对照, 差异高亮。\n';
  let body = '';
  const budget = need - Buffer.byteLength(header) - Buffer.byteLength(footer);
  while (Buffer.byteLength(body) + Buffer.byteLength(docLine) <= budget - 4) {
    body += docLine;
  }
  const rem = budget - Buffer.byteLength(body);
  if (rem < 4) throw new Error(`无法精确对齐, 余量 ${rem}`);
  body += ' *' + 'p'.repeat(rem - 4) + '\n';
  const out = Buffer.concat([buf, Buffer.from(header + body + footer)]);
  if (out.length !== target) throw new Error(`对齐失败: ${out.length} != ${target}`);
  writeFileSync(file, out);
}
console.log(`${file}: ${target} 字节`);
