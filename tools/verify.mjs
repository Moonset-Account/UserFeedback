#!/usr/bin/env node
/**
 * 一键验收：
 *
 *   node tools/verify.mjs
 *   node tools/verify.mjs --port 8123
 *
 * 启动本地静态服务 + 真实 headless Chrome，走完题面场景并打印每一步结果。
 */
import { runVerify } from './verify-core.mjs';

const portArg = process.argv.indexOf('--port');
const port = portArg > -1 ? Number.parseInt(process.argv[portArg + 1], 10) : 0;

const { failures } = await runVerify({
  port,
  log: (line) => console.log(line),
});

process.exit(failures === 0 ? 0 : 1);
