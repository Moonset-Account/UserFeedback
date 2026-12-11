// 边界与防御性测试：不依赖浏览器，验证核心在处理恶意/异常输入时的表现。
import test from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { ByteMeter, PublishManifest } from '../src/core.js';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const enc = new TextEncoder();

test('边界：空文件也能得到标准 SHA-256 摘要（e3b0c442…）', async () => {
  const m = new PublishManifest();
  const result = await m.upsert({ buildId: 'b', relPath: 'assets/empty.txt', bytes: new Uint8Array(0) });
  assert.equal(result.entry.bytes, 0);
  assert.equal(result.entry.sha256, 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855');
});

test('边界：单字节差异即便在首尾也会得到不同摘要', async () => {
  const m = new PublishManifest();
  const base = new Uint8Array(128).fill(0x61);
  const firstByte = base.slice();
  firstByte[0] = 0x62;
  const lastByte = base.slice();
  lastByte[127] = 0x62;

  const r0 = await m.upsert({ buildId: 'b', relPath: 'a/base.bin', bytes: base });
  const r1 = await m.upsert({ buildId: 'b', relPath: 'a/first.bin', bytes: firstByte });
  const r2 = await m.upsert({ buildId: 'b', relPath: 'a/last.bin', bytes: lastByte });
  assert.equal(new Set([r0.entry.sha256, r1.entry.sha256, r2.entry.sha256]).size, 3);
  for (const r of [r0, r1, r2]) assert.equal(r.entry.bytes, 128);
});

test('边界：内容在 1 字节与 1 MiB 之间跨越时计量与摘要都正确', async () => {
  const meter = new ByteMeter();
  const m = new PublishManifest({ meter });
  const one = await m.upsert({ buildId: 'b', relPath: 'x/one.bin', bytes: new Uint8Array([0]) });
  assert.equal(one.entry.bytes, 1);

  const big = new Uint8Array(1024 * 1024).fill(0x5a);
  const r = await m.upsert({ buildId: 'b', relPath: 'x/big.bin', bytes: big });
  assert.equal(r.entry.bytes, 1024 * 1024);
  assert.equal(meter.totalContentBytes, 1 + 1024 * 1024);
});

test('边界：同一公开路径的并发 upsert 串行落地，不重复建条目、不重复异或', async () => {
  const meter = new ByteMeter();
  const m = new PublishManifest({ meter });
  const contents = Array.from({ length: 5 }, (_, i) => enc.encode(`revision ${i}`));
  const results = await Promise.all(contents.map((bytes) => m.upsert({ buildId: 'b', relPath: 'assets/ui.js', bytes })));
  assert.equal(m.size, 1, '同路径并发写入只应留下一个条目');
  assert.equal(m.externalView().length, 1);
  assert.equal(m.list().length, 1);
  assert.equal(results[0].status, 'added');
  // 5 次写入内容互不相同，修订号应严格递增到 5。
  const revisions = results.map((r) => r.entry.revision).sort((a, b) => a - b);
  assert.deepEqual(revisions, [1, 2, 3, 4, 5]);
  const final = m.list()[0];
  assert.equal(final.revision, 5);
  // 指纹必须等于「只剩最终条目」时的指纹，证明没有残留的重复异或。
  const clean = new PublishManifest();
  const finalBytes = contents[contents.length - 1];
  await clean.upsert({ buildId: 'b', relPath: 'assets/ui.js', bytes: finalBytes });
  assert.equal(m.fingerprint, clean.fingerprint, '并发写入后指纹不得残留多余叶子');
  // 计量：5 份内容字节都确实被摘要过，不多不少。
  assert.equal(meter.totalContentBytes, contents.reduce((n, c) => n + c.byteLength, 0));
});

test('边界：一次失败的写入不会卡死后续写入队列', async () => {
  const m = new PublishManifest();
  await assert.rejects(() => m.upsert({ buildId: 'b', relPath: '../evil.js', bytes: new Uint8Array([1]) }));
  const ok = await m.upsert({ buildId: 'b', relPath: 'a.js', bytes: new Uint8Array([1]) });
  assert.equal(ok.status, 'added');
  assert.equal(m.size, 1);
  const ok2 = await m.upsert({ buildId: 'b', relPath: 'a.js', bytes: new Uint8Array([2]) });
  assert.equal(ok2.status, 'revised');
  assert.equal(ok2.entry.revision, 2);
});

test('防御：buildId 与 relPath 的边界组合路径不会被当成真实文件系统路径', async () => {
  const m = new PublishManifest();
  const combos = [
    ['..', 'a.js'],
    ['b', '../a.js'],
    ['b', 'a/../../a.js'],
    ['b', '/a.js'],
  ];
  for (const [buildId, relPath] of combos) {
    await assert.rejects(
      () => m.upsert({ buildId, relPath, bytes: new Uint8Array([1]) }),
      undefined,
      `应拒绝 ${buildId} / ${relPath}`,
    );
  }
  assert.equal(m.size, 0);
});

test('防御：公开路径在清单内唯一，同路径不同内容不会产生两个条目', async () => {
  const m = new PublishManifest();
  await m.upsert({ buildId: 'b', relPath: 'a.js', bytes: enc.encode('v1') });
  await m.upsert({ buildId: 'b', relPath: 'a.js', bytes: enc.encode('v2') });
  assert.equal(m.size, 1);
  assert.equal(m.externalView().length, 1);
  assert.equal(m.list()[0].revision, 2);
});

test('防御：清单对外视图不会因显示名带尖括号而产生注入风险的内容结构', async () => {
  const m = new PublishManifest();
  const tricky = '<img src=x onerror=alert(1)>';
  const result = await m.upsert({
    buildId: 'b',
    relPath: 'assets/report.html',
    bytes: enc.encode('<h1>ok</h1>'),
    displayName: tricky,
  });
  assert.equal(result.entry.displayName, tricky, '核心保留原样字符串，不做 HTML 拼接');
  // 对外视图不含显示名，因而不存在把该字符串送到外部的路径。
  assert.deepEqual(Object.keys(m.externalView()[0]).sort(), ['bytes', 'path', 'sha256']);
});

test('防御：静态服务器路径解析拒绝穿越，并正确映射根内文件', async () => {
  const { resolveSafe } = await import('../src/server.js');
  assert.equal(resolveSafe(ROOT, '/../etc/passwd'), null);
  assert.equal(resolveSafe(ROOT, '/%2e%2e/%2e%2e/etc/passwd'), null);
  assert.equal(resolveSafe(ROOT, '/..%2f..%2fetc'), null);
  assert.equal(resolveSafe(ROOT, '/a/%00/b'), null);
  assert.equal(resolveSafe(ROOT, '/%E0%A4%A'), null, '非法百分号编码应被拒绝');
  assert.equal(resolveSafe(ROOT, '/index.html'), path.join(ROOT, 'index.html'));
  assert.equal(resolveSafe(ROOT, '/'), path.join(ROOT, 'index.html'));
});

test('防御：静态服务器对方法、越界路径和缺失文件给出正确状态码', async (t) => {
  const { createStaticServer } = await import('../src/server.js');
  const server = createStaticServer(ROOT);
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  t.after(() => new Promise((r) => {
    server.closeAllConnections?.();
    server.close(r);
  }));
  const { port } = server.address();

  const request = (method, p) => new Promise((resolve, reject) => {
    const req = http.request({
      host: '127.0.0.1',
      port,
      path: p,
      method,
      agent: false,
      headers: { Connection: 'close' },
    }, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, body: Buffer.concat(chunks) }));
    });
    req.on('error', reject);
    req.end();
  });

  const ok = await request('GET', '/index.html');
  assert.equal(ok.status, 200);
  assert.match(ok.headers['content-type'], /text\/html/);
  assert.equal(ok.headers['x-content-type-options'], 'nosniff');
  assert.equal(ok.headers['cache-control'], 'no-store');
  assert.equal(ok.body.length, Number(ok.headers['content-length']));

  const head = await request('HEAD', '/index.html');
  assert.equal(head.status, 200);
  assert.equal(head.body.length, 0);
  assert.equal(head.headers['content-length'], ok.headers['content-length']);

  const missing = await request('GET', '/nope.html');
  assert.equal(missing.status, 404);

  const traversal = await request('GET', '/..%2f..%2f..%2fetc%2fpasswd');
  assert.ok(traversal.status === 403 || traversal.status === 404, '穿越必须被挡住');
  assert.equal(traversal.body.includes('root:'), false);

  const posted = await request('POST', '/index.html');
  assert.equal(posted.status, 405);
  assert.equal(posted.headers.allow, 'GET, HEAD');

  const fixture = await request('GET', '/fixtures/build-a/assets/ui.js');
  assert.equal(fixture.status, 200);
  assert.equal(fixture.body.length, 128);
});

test('性能：1000 个条目时构建清单仍在可接受时间内完成', async () => {
  const meter = new ByteMeter();
  const m = new PublishManifest({ meter });
  const t0 = performance.now();
  const chunk = new Uint8Array(256).fill(3);
  for (let i = 0; i < 1000; i += 1) {
    await m.upsert({ buildId: 'bulk', relPath: `assets/file-${i}.bin`, bytes: chunk });
  }
  const elapsed = performance.now() - t0;
  assert.equal(m.size, 1000);
  assert.equal(meter.totalContentBytes, 256 * 1000);
  assert.ok(elapsed < 10000, `1000 条目耗时 ${elapsed.toFixed(0)}ms，应在 10s 内`);
  assert.equal(m.externalView().length, 1000);
});
