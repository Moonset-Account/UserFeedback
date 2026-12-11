// Node 原生 test runner 包装：复用与浏览器完全相同的 suiteDefs。
// 运行：node --expose-gc --test tests/node.test.js  （或 npm test）
import { test } from 'node:test';
import { suiteDefs } from '../js/test/suites.js';
import { createAssertions } from '../js/test/harness.js';

for (const def of suiteDefs) {
  test(`${def.group} :: ${def.name}`, () => def.fn(createAssertions()));
}
