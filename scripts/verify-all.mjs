#!/usr/bin/env node
/**
 * scripts/verify-all.mjs
 * 一键核验（不依赖 bash/python 之外的任何安装）：
 *   1. 在 127.0.0.1 上启动零依赖静态文件服务（根目录 = 工作区）；
 *   2. 运行 Node 纯逻辑单元测试；
 *   3. 调用 tests/browser/run-browser-tests.mjs 的 Chrome CDP 集成测试。
 *
 * 用法: node scripts/verify-all.mjs [--port 8765] [--no-unit] [--chrome-bin PATH]
 * 这也是 run-tests.sh 在没有 python3 时的等价 Node 入口。
 */

import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';
import process from 'node:process';

import { runBrowserTests } from '../tests/browser/run-browser-tests.mjs';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

export { root, createStaticServer };

function parseArgs(argv) {
  const options = { port: Number(process.env.PORT || 8765), runUnit: true, chromeBin: process.env.CHROME_BIN || null };
  for (let i = 0; i < argv.length; i += 1) {
    const token = argv[i];
    if (token === '--port') options.port = Number(argv[++i]);
    else if (token.startsWith('--port=')) options.port = Number(token.slice('--port='.length));
    else if (token === '--no-unit') options.runUnit = false;
    else if (token === '--chrome-bin') options.chromeBin = argv[++i];
    else if (token.startsWith('--chrome-bin=')) options.chromeBin = token.slice('--chrome-bin='.length);
  }
  return options;
}

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.md': 'text/markdown; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.ico': 'image/x-icon',
  '.map': 'application/json; charset=utf-8',
};

function createStaticServer() {
  return http.createServer((request, response) => {
    try {
      const url = new URL(request.url, 'http://127.0.0.1');
      let pathname = decodeURIComponent(url.pathname);
      if (pathname === '/') pathname = '/index.html';
      const filePath = path.normalize(path.join(root, pathname));
      if (filePath !== root && !filePath.startsWith(root + path.sep)) {
        response.writeHead(403, { 'content-type': 'text/plain; charset=utf-8' });
        response.end('403 Forbidden');
        return;
      }
      fs.readFile(filePath, (error, data) => {
        if (error) {
          response.writeHead(404, { 'content-type': 'text/plain; charset=utf-8' });
          response.end(`404 Not Found: ${pathname}`);
          return;
        }
        response.writeHead(200, {
          'content-type': MIME[path.extname(filePath)] || 'application/octet-stream',
          'cache-control': 'no-store',
        });
        response.end(data);
      });
    } catch (error) {
      response.writeHead(500, { 'content-type': 'text/plain; charset=utf-8' });
      response.end(`500 Internal Error: ${String(error)}`);
    }
  });
}

function runUnitTests() {
  console.log('\n== [1/2] Node 纯逻辑单元测试 ==');
  const result = spawnSync(
    process.execPath,
    ['--test', 'tests/unit/model.test.js', 'tests/unit/reconcile.test.js'],
    { cwd: root, stdio: 'inherit' },
  );
  if (result.status !== 0) {
    throw new Error(`单元测试失败（exit ${result.status}）`);
  }
}

async function main() {
  const options = parseArgs(process.argv.slice(2));
  const server = createStaticServer();
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(options.port, '127.0.0.1', resolve);
  });
  const baseUrl = `http://127.0.0.1:${options.port}`;
  console.log(`静态服务（Node 内置）已启动: ${baseUrl}/index.html`);
  console.log(`测试页: ${baseUrl}/tests/browser/run.html`);

  try {
    if (options.runUnit) {
      runUnitTests();
    }
    console.log('\n== [2/2] Chrome CDP 浏览器集成测试 ==');
    const browserExit = await runBrowserTests({
      baseUrl,
      chromeBin: options.chromeBin,
      help: false,
    });
    return browserExit ?? 0;
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
}

const invokedDirectly = process.argv[1]
  && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);

if (invokedDirectly) {
  main()
    .then((code) => {
      process.exitCode = code;
    })
    .catch((error) => {
      console.error('\nverify-all 失败:', error && error.stack ? error.stack : String(error));
      process.exitCode = 1;
    });
}
