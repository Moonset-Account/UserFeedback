import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { dirname, join, extname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { scanForInternalReferences } from '../../src/engine.js';

const root = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
};

/** 与 tools/serve.mjs 同构的最小本地静态服务（仅 127.0.0.1，零外部地址） */
function startServer() {
  const seen = [];
  const server = createServer(async (req, res) => {
    seen.push(req.url);
    const urlPath = decodeURIComponent(new URL(req.url, 'http://127.0.0.1').pathname);
    const filePath = join(root, urlPath === '/' ? 'index.html' : urlPath);
    try {
      const s = await stat(filePath);
      if (s.isDirectory()) throw new Error('dir');
      const body = await readFile(filePath);
      res.writeHead(200, { 'Content-Type': MIME[extname(filePath)] || 'application/octet-stream' });
      res.end(body);
    } catch {
      res.writeHead(404).end('not found');
    }
  });
  return new Promise((resolve) => {
    server.listen(0, '127.0.0.1', () => resolve({
      server, seen, port: server.address().port,
      url: (path) => `http://127.0.0.1:${server.address().port}${path}`,
    }));
  });
}

const fetchText = async (url) => {
  const res = await fetch(url);
  return { status: res.status, body: await res.text() };
};

test('真实 HTTP 阳性对照: 探针资源可经 localhost 取回（证明服务与抓取链路有效）', async () => {
  const srv = await startServer();
  try {
    const { status, body } = await fetchText(srv.url('/tests/browser/fixtures/internal/probe.js'));
    assert.equal(status, 200);
    assert.match(body, /__probeLoaded/);
    assert.ok(srv.seen.some((u) => u.includes('probe.js')));
  } finally {
    srv.server.close();
  }
});

test('真实 HTTP: 成品页面经服务取回后，内部地址特征扫描为零命中', async () => {
  const srv = await startServer();
  try {
    const { status, body } = await fetchText(srv.url('/dist/paper-public-excerpt.html'));
    assert.equal(status, 200);
    assert.deepEqual(scanForInternalReferences(body), []);
    assert.ok(!/url\s*\(/i.test(body));
    assert.ok(!/background-image/i.test(body));
    assert.ok(!body.includes('/internal/'));
    assert.equal((body.match(/\.surface-\d\s*\{\s*background-color/g) || []).length, 3);
  } finally {
    srv.server.close();
  }
});

test('真实 HTTP: 若错误请求源稿中的内部纹理路径，本地服务返回 404 且不转发任何外部主机', async () => {
  const srv = await startServer();
  try {
    const paths = ['/internal/alpha.png', '/internal/figure-proof.png'];
    for (const p of paths) {
      const res = await fetch(srv.url(p));
      assert.equal(res.status, 404, `${p} 应为 404（合成工作区不存在该文件）`);
    }
    // 服务记录的全部主机名只能是 127.0.0.1
    assert.ok(srv.seen.every((u) => u.startsWith('/')));
  } finally {
    srv.server.close();
  }
});

test('真实 HTTP: 工作台与测试运行器页面本身均可正常返回', async () => {
  const srv = await startServer();
  try {
    for (const p of ['/', '/index.html', '/tests/browser/runner.html',
      '/tests/browser/fixtures/positive-control.html']) {
      const res = await fetch(srv.url(p));
      assert.equal(res.status, 200, `${p} 应返回 200`);
    }
  } finally {
    srv.server.close();
  }
});

test('真实 HTTP: ES Module 与 HTML 的 Content-Type 正确（浏览器模块加载硬性要求）', async () => {
  const srv = await startServer();
  try {
    const js = await fetch(srv.url('/src/engine.js'));
    assert.equal(js.status, 200);
    assert.match(js.headers.get('content-type'), /javascript/);
    const html = await fetch(srv.url('/index.html'));
    assert.match(html.headers.get('content-type'), /text\/html/);
  } finally {
    srv.server.close();
  }
});
