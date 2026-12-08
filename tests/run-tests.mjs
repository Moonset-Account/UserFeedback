#!/usr/bin/env node
// 命令行核验入口：node tests/run-tests.mjs
import { runTests } from './tests.mjs';

const results = runTests();
let failed = 0;
for (const r of results) {
  if (r.pass) {
    console.log(`PASS  ${r.name}`);
  } else {
    failed++;
    console.error(`FAIL  ${r.name}\n      ${r.error}`);
  }
}
console.log(`\n${results.length - failed}/${results.length} 通过`);
process.exit(failed ? 1 : 0);
