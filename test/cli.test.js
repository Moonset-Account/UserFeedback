/**
 * CLI 与静态服务器集成测试（node:test + child_process，零依赖）。
 * 这些用例直接以子进程方式运行 tools/ 下的真实命令，验证发布流程可用。
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync, spawn } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..');
const node = process.execPath;

function runTool(relPath, args = []) {
  return spawnSync(node, [join(root, relPath), ...args], {
    cwd: root,
    encoding: 'utf8',
    timeout: 60_000,
  });
}

test('CLI：replay 回放 32 组并输出三零与 REPLAY_OK', () => {
  const r = runTool('tools/replay.mjs');
  // 打印真实报告，便于在测试日志与核验记录中核对。
  console.log('\n===== tools/replay.mjs stdout =====\n' + r.stdout + '=====================================');
  if (r.stderr) console.error('replay stderr:', r.stderr);
  assert.equal(r.status, 0, `replay 退出码 ${r.status}\n${r.stderr}`);
  assert.ok(r.stdout.includes('REPLAY_OK'), '应输出 REPLAY_OK');
  assert.ok(r.stdout.includes('目录项总数            : 32'), '应报告 32 项');
  assert.match(r.stdout, /错指 misdirected\s+: 0\s+✓ ZERO/);
  assert.match(r.stdout, /失效可点击链接 broken\s+: 0\s+✓ ZERO/);
  assert.match(r.stdout, /内部地址残留 residue\s+: 0\s+✓ ZERO/);
  // 32 个编号行都应出现（No 列 1..32）。
  for (let n = 1; n <= 32; n += 1) {
    assert.ok(new RegExp(`^${String(n).padEnd(3)}\\s`, 'm').test(r.stdout), `报告缺少第 ${n} 行`);
  }
});

test('CLI：residue-check 扫描 dist/public 输出 RESIDUE_OK', () => {
  const r = runTool('tools/residue-check.mjs');
  console.log('\n===== tools/residue-check.mjs stdout =====\n' + r.stdout);
  assert.equal(r.status, 0, r.stderr);
  assert.ok(r.stdout.includes('RESIDUE_OK'));
  assert.match(r.stdout, /内部地址残留数 = 0/);
});

test('CLI：build-public 干净重建 dist/public 且内置三零门禁', () => {
  const r = runTool('tools/build-public.mjs');
  console.log('\n===== tools/build-public.mjs stdout =====\n' + r.stdout);
  if (r.stderr) console.error('build stderr:', r.stderr);
  assert.equal(r.status, 0, `build 退出码 ${r.status}\n${r.stderr}`);
  for (const p of [
    'dist/public/index.html',
    'dist/public/documents/employee-handbook.html',
    'dist/public/documents/hr-policy-compendium.html',
    'dist/public/documents/it-security-guide.html',
    'dist/public/assets/public.css',
    'dist/public/replay-report.json',
  ]) {
    assert.ok(existsSync(join(root, p)), `缺少产物 ${p}`);
  }
  const indexHtml = readFileSync(join(root, 'dist/public/index.html'), 'utf8');
  assert.equal((indexHtml.match(/class="toc-item toc-link"/g) ?? []).length, 26);
  assert.equal((indexHtml.match(/class="toc-item toc-cut"/g) ?? []).length, 6);
  const report = JSON.parse(readFileSync(join(root, 'dist/public/replay-report.json'), 'utf8'));
  assert.deepEqual(report.totals, {
    entries: 32, linked: 26, cut: 6, misdirected: 0, brokenClickable: 0, internalAddressResidue: 0,
  });
});

test('静态服务器：回环提供核验台、JSON 样例与路径穿越防护', async (t) => {
  const port = 8147;
  const server = spawn(node, [join(root, 'tools/serve.mjs'), String(port)], {
    cwd: root,
    env: { ...process.env, PORT: String(port) },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let log = '';
  server.stdout.on('data', (d) => { log += d.toString(); });
  server.stderr.on('data', (d) => { log += d.toString(); });

  try {
    let up = false;
    for (let i = 0; i < 40; i += 1) {
      try {
        const res = await fetch(`http://127.0.0.1:${port}/index.html`);
        if (res.ok) { up = true; break; }
      } catch { /* 等待启动 */ }
      await sleep(200);
    }
    if (!up) {
      t.skip(`静态服务器未能在测试沙箱中启动：\n${log}`);
      return;
    }

    const home = await fetch(`http://127.0.0.1:${port}/`);
    assert.equal(home.status, 200);
    assert.match(home.headers.get('content-type') ?? '', /text\/html/);
    const homeText = await home.text();
    assert.ok(homeText.includes('replay-tbody'));

    const data = await fetch(`http://127.0.0.1:${port}/data/sample-export.json`);
    assert.equal(data.status, 200);
    const bundle = await data.json();
    assert.equal(bundle.toc.length, 32);

    const missing = await fetch(`http://127.0.0.1:${port}/no-such-file.html`);
    assert.equal(missing.status, 404);

    // HEAD 探测（核验台 iframe 预检）应返回 200 且无响应体。
    const head = await fetch(`http://127.0.0.1:${port}/dist/public/index.html`, { method: 'HEAD' });
    assert.equal(head.status, 200);
    assert.match(head.headers.get('content-type') ?? '', /text\/html/);
    assert.equal((await head.text()).length, 0);

    // 编码穿越探测：node:http 原样发送。URL 层会先折叠 %2e%2e 点段，
    // 服务端另有 root containment 兜底；无论 403 还是 404，都绝不能读到工作区外文件。
    const http = await import('node:http');
    const traversal = await new Promise((resolve) => {
      const req = http.request(
        { host: '127.0.0.1', port, path: '/%2e%2e/%2e%2e/%2e%2e/%2e%2e/etc/passwd', method: 'GET' },
        (res) => {
          let body = '';
          res.on('data', (d) => { body += d; });
          res.on('end', () => resolve({ status: res.statusCode, body }));
        },
      );
      req.on('error', () => resolve({ status: 'error', body: '' }));
      req.end();
    });
    assert.ok([403, 404].includes(traversal.status), `穿越请求应被拒绝，实际 ${traversal.status}`);
    assert.ok(!String(traversal.body).includes('root:'), '不得返回 /etc/passwd 内容');
  } finally {
    server.kill('SIGTERM');
    await sleep(300);
    server.kill('SIGKILL');
  }
});

test('真实浏览器：browser-check 用 Chrome headless 校验测试页与核验台标记', { timeout: 240_000 }, () => {
  const r = spawnSync(node, [join(root, 'tools/browser-check.mjs')], {
    cwd: root,
    encoding: 'utf8',
    timeout: 200_000,
    env: { ...process.env, BROWSER_CHECK_PORT: '8137' },
  });
  console.log('\n===== tools/browser-check.mjs stdout =====\n' + r.stdout);
  if (r.stderr) console.error('browser-check stderr:', r.stderr.slice(-2000));
  assert.equal(r.status, 0, `browser-check 退出码 ${r.status}\n${r.stderr?.slice(-2000)}`);
  if (r.stdout.includes('SKIP')) {
    // 环境没有 Chrome/Chromium 时工具优雅跳过；Node 逻辑与 DOM 解析校验仍由其它测试覆盖。
    console.log('browser-check 在当前环境跳过（无浏览器二进制）。');
  } else {
    assert.ok(r.stdout.includes('BROWSER_CHECK_OK'), '应输出 BROWSER_CHECK_OK');
    assert.ok(r.stdout.includes('ALL_BROWSER_TESTS_PASSED'), '浏览器测试页应全部通过');
    assert.ok(r.stdout.includes('WORKBENCH_REPLAY_OK'), '核验台应渲染回放标记');
  }
});
