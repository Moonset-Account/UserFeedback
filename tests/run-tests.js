// Node 入口：node tests/run-tests.js（零依赖，Node >= 16；package.json 声明 type: module）。
import { createHarness, reportToConsole } from './harness.js';
import { defineCoreTests } from './cases.js';

const harness = createHarness();
defineCoreTests(harness);

const results = await harness.run();
const code = reportToConsole(results);
process.exit(code);
