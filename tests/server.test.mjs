import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { once } from 'node:events';

import { createServer } from '../server.mjs';
import { BLOCK_BYTES } from '../lib/blocks.mjs';
import { buildSite } from '../tools/build-blocks.mjs';

async function withServer(fn) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'press-http-'));
  try {
    writeReleasesInto(dir);
    buildSite({ publicDir: dir, releaseDir: path.join(dir, 'releases') });

    const server = createServer({ publicDir: dir });
    server.listen(0, '127.0.0.1');
    await once(server, 'listening');
    const { port } = server.address();
    const origin = `http://127.0.0.1:${port}`;
    try {
      return await fn({ origin, port, dir });
    } finally {
      await new Promise((resolve) => server.close(resolve));
    }
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
}

function writeReleasesInto(dir) {
  // buildSite 自己会写发布物；这里先建目录，避免工具顺序耦合。
  fs.mkdirSync(path.join(dir, 'releases'), { recursive: true });
}

test('服务端：入口页可读，且入口前后不预置块直链', async () => {
  await withServer(async ({ origin }) => {
    for (const rev of ['R1', 'R2']) {
      const response = await fetch(`${origin}/entry/${rev}/`);
      assert.equal(response.status, 200);
      assert.match(response.headers.get('content-type'), /text\/html/);
      const html = await response.text();
      assert.ok(html.includes(`本页入口 ${rev}`));
      assert.ok(!html.includes('src=') || !html.includes('.bin'), '入口不应预载 .bin');
      assert.equal(response.headers.get('cache-control'), 'no-store');
    }
  });
});

test('服务端：四个块均为 4096 字节且内容互不相同', async () => {
  await withServer(async ({ origin }) => {
    const blobs = new Map();
    for (const rev of ['R1', 'R2']) {
      for (const kind of ['layout', 'verify']) {
        const response = await fetch(`${origin}/releases/${rev}.${kind}.bin`);
        assert.equal(response.status, 200);
        const buffer = await response.arrayBuffer();
        assert.equal(buffer.byteLength, BLOCK_BYTES, `${rev}.${kind}.bin`);
        assert.equal(response.headers.get('content-type'), 'application/octet-stream');
        blobs.set(`${rev}.${kind}`, Buffer.from(buffer));
      }
    }
    const values = [...blobs.values()].map((b) => b.toString('base64'));
    assert.equal(new Set(values).size, 4, '四个块内容应互不相同');
  });
});

test('服务端：清单摘要与块实际摘要一致', async () => {
  await withServer(async ({ origin }) => {
    const { createHash } = await import('node:crypto');
    const manifest = await (await fetch(`${origin}/releases/manifest.json`)).json();
    assert.equal(manifest.blockBytes, BLOCK_BYTES);
    assert.deepEqual(
      manifest.generations.map((g) => g.rev),
      ['R1', 'R2'],
    );
    for (const generation of manifest.generations) {
      for (const [kind, key] of [
        ['layout', 'layoutSha256'],
        ['verify', 'verifySha256'],
      ]) {
        const buffer = Buffer.from(
          await (await fetch(`${origin}/releases/${generation.rev}.${kind}.bin`)).arrayBuffer(),
        );
        const actual = createHash('sha256').update(buffer).digest('hex');
        assert.equal(actual, generation[key], `${generation.rev}.${kind}`);
      }
    }
  });
});

test('服务端：HEAD / 404 / 405 与路径穿越边界', async () => {
  await withServer(async ({ origin }) => {
    const head = await fetch(`${origin}/releases/R1.layout.bin`, { method: 'HEAD' });
    assert.equal(head.status, 200);
    assert.equal(head.headers.get('content-length'), String(BLOCK_BYTES));

    assert.equal((await fetch(`${origin}/releases/R9.layout.bin`)).status, 404);
    assert.equal((await fetch(`${origin}/entry/R9/`)).status, 404);
    assert.equal((await fetch(`${origin}/`, { method: 'PUT' })).status, 405);
    assert.equal((await fetch(`${origin}/`, { method: 'HEAD' })).status, 200);

    for (const probe of [
      '/releases/%2e%2e/%2e%2e/package.json',
      '/../package.json',
      '/releases/..%2f..%2fserver.mjs',
      '/releases/%00.html',
    ]) {
      const response = await fetch(origin + probe);
      assert.ok(
        response.status === 400 || response.status === 404,
        `${probe} 得到 ${response.status}，不应泄漏工作区文件`,
      );
      const body = await response.text();
      assert.ok(!body.includes('"private": true'), `${probe} 泄漏了 package.json`);
    }
  });
});
