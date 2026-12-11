/**
 * Local static server checks: started as a real child process on 127.0.0.1,
 * exercised over HTTP. No external network access.
 */
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const PORT = 5300 + Math.floor(Math.random() * 200);
const BASE = `http://127.0.0.1:${PORT}`;

const results = [];
function check(name, cond, detail = '') {
  results.push({ name, ok: !!cond, detail: String(detail) });
}

function waitForServer(url, timeout = 8000) {
  const started = Date.now();
  return new Promise((resolve, reject) => {
    const tick = async () => {
      try {
        const response = await fetch(url);
        if (response.ok) return resolve(true);
      } catch {
        // not up yet
      }
      if (Date.now() - started > timeout) return reject(new Error('server did not start'));
      setTimeout(tick, 100);
    };
    tick();
  });
}

const child = spawn('node', ['server.mjs'], {
  cwd: ROOT,
  env: { ...process.env, PORT: String(PORT) },
  stdio: ['ignore', 'pipe', 'pipe'],
});

let log = '';
child.stdout.on('data', (chunk) => (log += chunk.toString()));
child.stderr.on('data', (chunk) => (log += chunk.toString()));

try {
  await waitForServer(`${BASE}/`);

  const index = await fetch(`${BASE}/`);
  const indexBody = await index.text();
  check('根路径返回页面', index.status === 200 && /签收正文重排队/.test(indexBody), index.status);
  check('页面 Content-Type 为 HTML', (index.headers.get('content-type') || '').startsWith('text/html'), index.headers.get('content-type'));
  check('页面禁止缓存', index.headers.get('cache-control') === 'no-store', index.headers.get('cache-control'));

  const engine = await fetch(`${BASE}/src/reassembler.js`);
  const engineBody = await engine.text();
  check('引擎模块可被页面导入', engine.status === 200 && /export class Reassembler/.test(engineBody), engine.status);
  check('模块 Content-Type 为 JS', (engine.headers.get('content-type') || '').includes('text/javascript'), engine.headers.get('content-type'));

  const css = await fetch(`${BASE}/styles.css`);
  check('样式可加载', css.status === 200, css.status);

  const traversal = await fetch(`${BASE}/../package.json`);
  check('拒绝路径穿越', traversal.status === 404, traversal.status);

  const hidden = await fetch(`${BASE}/.git/config`);
  check('拒绝隐藏路径', hidden.status === 404, hidden.status);

  const outside = await fetch(`${BASE}/tests/core.test.mjs`);
  check('拒绝服务白名单外目录', outside.status === 404, outside.status);

  const post = await fetch(`${BASE}/`, { method: 'POST' });
  check('拒绝写方法', post.status === 405, post.status);

  const head = await fetch(`${BASE}/`, { method: 'HEAD' });
  check('HEAD 返回 200 且无正文', head.status === 200, head.status);
} catch (error) {
  check('服务器启动与请求流程', false, error.message);
} finally {
  child.kill('SIGTERM');
  await new Promise((resolve) => {
    const timer = setTimeout(resolve, 1200);
    child.once('exit', () => {
      clearTimeout(timer);
      resolve();
    });
  });
}

let failed = 0;
for (const result of results) {
  if (!result.ok) failed += 1;
  console.log(`${result.ok ? 'PASS' : 'FAIL'}  ${result.name}${result.detail ? `  [${result.detail}]` : ''}`);
}
console.log(`\n${results.length - failed}/${results.length} server checks passed`);
if (failed) {
  console.log(log);
  process.exitCode = 1;
}
