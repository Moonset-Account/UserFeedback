// 本地核验 CLI：自己起一个本地服务，按真实 HTTP 走一遍关键路径，然后打印结果。
// 只在 127.0.0.1 上运行，不用外部网络，也不依赖任何第三方包。
//
// 用法：node scripts/verify-local.mjs

import { runVerification } from './verify-core.mjs';

const { failed } = await runVerification({ port: 0 });
if (failed.length) process.exitCode = 1;
