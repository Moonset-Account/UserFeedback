#!/usr/bin/env node
// 本地静态服务入口：node tools/serve.js [--port 8123] [--host 127.0.0.1]
// 仅监听回环地址，根目录为工作区；打开 http://127.0.0.1:8123/ 即进入浏览器实验入口。
const path = require('path');
const { startStaticServer } = require('./http-server');

function parseArgs(argv) {
  const args = { port: 8123, host: '127.0.0.1' };
  for (let i = 2; i < argv.length; i++) {
    if (argv[i] === '--port') args.port = Number(argv[++i]);
    else if (argv[i] === '--host') args.host = argv[++i];
    else if (argv[i] === '--root') args.root = path.resolve(argv[++i]);
  }
  return args;
}

async function main() {
  const args = parseArgs(process.argv);
  const srv = await startStaticServer({ port: args.port, host: args.host, root: args.root });
  console.log('LISTENING ' + srv.baseUrl + '/');
  console.log('浏览器入口: ' + srv.baseUrl + '/web/index.html');
  console.log('按 Ctrl+C 停止。');
  const shutdown = () => { srv.server.close(() => process.exit(0)); };
  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
}

main().catch((e) => {
  console.error('服务启动失败:', e && e.stack ? e.stack : e);
  process.exit(1);
});
