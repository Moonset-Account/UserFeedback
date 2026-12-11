#!/usr/bin/env node
/*
 * 端到端测试编排：启动本地静态服务器 → 用真实 Chromium 跑浏览器断言 → 关停。
 * 全部在 127.0.0.1 上运行，不联网、不安装依赖。
 * 如果本机缺少 Python Playwright 或浏览器，会明确报告“跳过原因”，而不是伪造成通过。
 */
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { existsSync } from 'node:fs';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..');
const serverPath = join(root, 'server.mjs');
const e2ePath = join(root, 'test', 'e2e', 'browser_e2e.py');

export function runServer() {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [serverPath, '--port', '0'], {
      cwd: root,
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    let buffer = '';
    const timer = setTimeout(() => {
      child.kill();
      reject(new Error('服务器 10 秒内未就绪'));
    }, 10_000);
    child.stdout.setEncoding('utf8');
    child.stdout.on('data', (chunk) => {
      buffer += chunk;
      const match = buffer.match(/ANNOTATION_LISTENING (\d+)/);
      if (match) {
        clearTimeout(timer);
        resolve({ child, port: Number(match[1]) });
      }
    });
    child.stderr.setEncoding('utf8');
    child.stderr.on('data', (chunk) => process.stderr.write(chunk));
    child.on('exit', (code) => {
      if (!buffer.includes('ANNOTATION_LISTENING')) {
        clearTimeout(timer);
        reject(new Error(`服务器提前退出，代码 ${code}`));
      }
    });
  });
}

function runE2E(url) {
  return new Promise((resolve, reject) => {
    const child = spawn('python3', ['-I', e2ePath, url], {
      cwd: root,
      stdio: 'inherit',
    });
    child.on('error', reject);
    child.on('exit', (code) => resolve(code ?? 1));
  });
}

function ensurePlaywright() {
  return new Promise((resolve) => {
    const child = spawn('python3', ['-I', '-c', 'import playwright.sync_api'], { stdio: 'ignore' });
    child.on('error', () => resolve(false));
    child.on('exit', (code) => resolve(code === 0));
  });
}

export async function runBrowserE2E() {
  if (!existsSync(e2ePath)) {
    return { status: 'missing-script', message: e2ePath };
  }
  if (!(await ensurePlaywright())) {
    return { status: 'skipped', message: '本机没有可用的 Python Playwright（未联网安装）。' };
  }
  let server;
  try {
    server = await runServer();
    const url = `http://127.0.0.1:${server.port}/`;
    console.log(`E2E 目标：${url}`);
    const code = await runE2E(url);
    return { status: code === 0 ? 'passed' : 'failed', code };
  } catch (error) {
    return { status: 'error', message: error.message };
  } finally {
    server?.child.kill('SIGTERM');
  }
}

// 直接 `node test/ui.e2e.mjs` 运行时也给出一致的结果与退出码。
if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const result = await runBrowserE2E();
  if (result.status === 'passed') {
    console.log('E2E 通过');
    process.exitCode = 0;
  } else if (result.status === 'skipped') {
    console.error(`跳过：${result.message}`);
    process.exitCode = 2;
  } else {
    console.error(`E2E 未通过：${result.status} ${result.message ?? ''}`);
    process.exitCode = 1;
  }
}
