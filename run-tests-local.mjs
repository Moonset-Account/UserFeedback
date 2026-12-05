// 临时本地运行器：Node 16 没有内置 node:test，用最小 test() 垫片执行
// tests/framingPlanner.test.mjs 中的同一批场景。
// 正式验收命令仍为 Node 24 下的 `node --test tests/*.test.mjs`。
import { readFileSync, writeFileSync, rmSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

const tests = [];
const test = (name, fn) => tests.push({ name, fn });
globalThis.__miniTest = test;

const srcPath = new URL('./tests/framingPlanner.test.mjs', import.meta.url);
let src = readFileSync(srcPath, 'utf8');
src = src
  .replace(
    `import { test } from 'node:test';`,
    `// node:test shim injected by run-tests-local.mjs`,
  )
  .replace(
    `from '../src/framingPlanner.mjs'`,
    `from './src/framingPlanner.mjs'`,
  );
const tmp = new URL(
  `./.tmp-tests-${process.pid}-${Date.now()}.mjs`,
  import.meta.url,
);
writeFileSync(tmp, `const test = globalThis.__miniTest;\n` + src);

async function main() {
  try {
    await import(pathToFileURL(tmp.pathname).href);
    let pass = 0;
    let fail = 0;
    for (const t of tests) {
      try {
        await t.fn();
        pass++;
        console.log(`ok - ${t.name}`);
      } catch (err) {
        fail++;
        console.error(`FAIL - ${t.name}`);
        console.error(err && err.stack ? err.stack : err);
      }
    }
    console.log(`\n${pass} passed, ${fail} failed, ${tests.length} total`);
    process.exitCode = fail ? 1 : 0;
  } finally {
    try {
      rmSync(tmp);
    } catch {}
  }
}

main();
