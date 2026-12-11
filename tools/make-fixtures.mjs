// 生成随题合成样例：两份构建、一份 128 字节 ui.js（仅一字节差异）、
// 同名不同目录且字节完全相同的 ui.js.map、以及第二轮增量发布的修订文件。
// 只写本地 fixtures/ 目录，不访问网络。
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const FIXTURES = path.join(ROOT, 'fixtures');

function uiSource(buildLetter, revision) {
  const head = '// ui.js synthetic publish-desk fixture\n';
  const body = `export const ui = { build: "${buildLetter}", revision: ${revision} };\n`;
  const pad = 128 - head.length - body.length;
  if (pad < 1) throw new Error('ui.js template too long');
  const source = head + body + ' '.repeat(pad - 1) + '\n';
  if (Buffer.byteLength(source, 'utf8') !== 128) {
    throw new Error('ui.js must be exactly 128 bytes');
  }
  return source;
}

function html(buildLabel) {
  return `<!doctype html>
<html lang="zh-CN">
  <head><meta charset="utf-8"><title>${buildLabel}</title></head>
  <body><main><h1>${buildLabel}</h1><p>合成样例页面</p></main></body>
</html>
`;
}

const uiA = uiSource('a', 1);
const uiB = uiSource('b', 1);
const uiBRev2 = uiSource('b', 2);
if (uiA === uiB) throw new Error('builds must differ');
if (uiB === uiBRev2) throw new Error('revision must differ');

// 同名不同目录、字节完全相同的映射文件（故意跨构建逐字节一致）。
const mapSource = '{"version":3,"file":"ui.js","sources":["ui.js"],"sourcesContent":[],"names":[],"mappings":""}';

const files = new Map([
  ['build-a/index.html', html('构建 A')],
  ['build-a/assets/ui.js', uiA],
  ['build-a/assets/ui.js.map', mapSource],
  ['build-a/assets/empty.txt', ''],
  ['build-b/index.html', html('构建 B')],
  ['build-b/assets/ui.js', uiB],
  ['build-b/assets/ui.js.map', mapSource],
  ['revisions/build-b/assets/ui.js', uiBRev2],
]);

fs.rmSync(FIXTURES, { recursive: true, force: true });
for (const [rel, content] of files) {
  const target = path.join(FIXTURES, rel);
  fs.mkdirSync(path.dirname(target), { recursive: true });
  fs.writeFileSync(target, content);
}

const index = {
  note: '随题合成样例，仅本地使用',
  builds: [
    {
      id: 'build-a',
      label: '构建 A',
      root: 'fixtures/build-a',
      files: ['index.html', 'assets/ui.js', 'assets/ui.js.map', 'assets/empty.txt'],
    },
    {
      id: 'build-b',
      label: '构建 B',
      root: 'fixtures/build-b',
      files: ['index.html', 'assets/ui.js', 'assets/ui.js.map'],
    },
  ],
  revision: {
    buildId: 'build-b',
    root: 'fixtures/revisions/build-b',
    path: 'assets/ui.js',
  },
};
fs.writeFileSync(path.join(FIXTURES, 'index.json'), JSON.stringify(index, null, 2) + '\n');

console.log('fixtures written:', files.size, 'files; index.json');
console.log('ui.js lengths:', Buffer.byteLength(uiA), Buffer.byteLength(uiB), Buffer.byteLength(uiBRev2));
