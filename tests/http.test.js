// HTTP 集成测试：真实启动公开/内网两台 127.0.0.1 静态服务器。
// 运行：node --test tests/
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { readdir, readFile } from 'node:fs/promises';
import { createStaticServer, listen } from '../server/static-server.js';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, '..');

let publicBase;
let internalBase;
let publicServer;
let internalServer;

before(async () => {
  const pub = createStaticServer(resolve(root, 'public-site'));
  const internal = createStaticServer(resolve(root, 'internal-site'));
  publicServer = pub.server;
  internalServer = internal.server;
  const p1 = await listen(publicServer, 0);
  const p2 = await listen(internalServer, 0);
  publicBase = `http://127.0.0.1:${p1.port}`;
  internalBase = `http://127.0.0.1:${p2.port}`;
});

after(async () => {
  await new Promise((r) => publicServer.close(r));
  await new Promise((r) => internalServer.close(r));
});

async function listFiles(dir) {
  const out = [];
  for (const entry of await readdir(dir, { withFileTypes: true })) {
    const full = resolve(dir, entry.name);
    if (entry.isDirectory()) out.push(...(await listFiles(full)));
    else out.push(full);
  }
  return out;
}

test('磁盘层面：public-site 内不存在任何 source map 文件', async () => {
  const files = await listFiles(resolve(root, 'public-site'));
  const maps = files.filter((f) => f.endsWith('.map') || f.includes('source-map') || f.includes('sourcemap'));
  assert.deepEqual(maps, []);
});

test('公开站：两版 shell.js 均可下载，且内容不含 sourceMappingURL', async () => {
  for (const path of ['/evening/shell.js', '/morning/shell.js']) {
    const res = await fetch(publicBase + path);
    assert.equal(res.status, 200, path);
    const text = await res.text();
    assert.ok(!text.includes('sourceMappingURL'), `${path} 不得暴露映射引用`);
  }
});

test('外网从两个生产入口取得的源码映射数均为零（常见 map 路径全部 404）', async () => {
  const candidates = [
    '/evening/shell.js.map',
    '/morning/shell.js.map',
    '/evening/shell.map',
    '/morning/shell.map',
    '/maps/evening.map',
    '/maps/morning.map',
    '/sourcemap.json',
  ];
  let mapCount = 0;
  for (const path of candidates) {
    const res = await fetch(publicBase + path);
    if (res.status === 200) mapCount += 1;
    assert.equal(res.status, 404, `${path} 应返回 404`);
  }
  assert.equal(mapCount, 0);
});

test('公开站无法通过 ../ 穿越读取内网站的 map', async () => {
  const attempts = [
    '/../internal-site/data/evening-map.js',
    '/..%2finternal-site%2fdata%2fevening-map.js',
    '/%2e%2e/%2e%2e/internal-site/data/morning-map.js',
  ];
  for (const path of attempts) {
    const res = await fetch(publicBase + path);
    assert.notEqual(res.status, 200, `${path} 不得成功`);
    assert.ok([403, 404].includes(res.status), `${path} 应被拦截`);
  }
});

test('内网站：map 与源稿仅在 8081 根内可取，公开站拿不到', async () => {
  const resInternal = await fetch(internalBase + '/data/evening-map.js');
  assert.equal(resInternal.status, 200);
  const mapText = await resInternal.text();
  assert.ok(mapText.includes('mappings'));

  // 同样的相对路径在公开站不存在。
  const resPublic = await fetch(publicBase + '/data/evening-map.js');
  assert.equal(resPublic.status, 404);
});

test('健康检查端点可用', async () => {
  const res = await fetch(publicBase + '/healthz');
  assert.equal(res.status, 200);
  assert.equal(await res.text(), 'ok');
});

test('公开 shell.js 与内网源稿是不同文件（生成脚本不含源稿行信息）', async () => {
  const shell = await (await fetch(publicBase + '/evening/shell.js')).text();
  const sourceFile = await readFile(resolve(root, 'internal-site/data/evening-source.js'), 'utf8');
  assert.ok(!shell.includes('foldInside(end: number)'));
  assert.ok(sourceFile.includes('foldInside(end: number)'));
});
