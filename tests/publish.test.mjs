import test from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import {
  ByteMeter,
  PublishManifest,
  fromHex,
  normalizeDisplayName,
  normalizeRelPath,
  normalizeBuildId,
  sha256Hex,
  toHex,
} from '../src/core.js';

const enc = new TextEncoder();
const sha = (s) => crypto.createHash('sha256').update(s).digest('hex');

// 128 字节 ui.js：与 tools/make-fixtures.mjs 相同的构造方式，但测试自带独立内容。
function ui128(buildLetter, revision) {
  const head = '// ui.js synthetic publish-desk fixture\n';
  const body = `export const ui = { build: "${buildLetter}", revision: ${revision} };\n`;
  const source = head + body + ' '.repeat(128 - head.length - body.length - 1) + '\n';
  assert.equal(Buffer.byteLength(source), 128);
  return enc.encode(source);
}

test('两个构建的 ui.js 仅一字节差异，摘要不同且各自回到自己的公开路径', async () => {
  const a = ui128('a', 1);
  const b = ui128('b', 1);
  assert.equal(a.byteLength, 128);
  assert.equal(b.byteLength, 128);
  let diffs = 0;
  for (let i = 0; i < 128; i += 1) if (a[i] !== b[i]) diffs += 1;
  assert.equal(diffs, 1, '样例必须只差一个字节');

  const meter = new ByteMeter();
  const m = new PublishManifest({ meter });
  const ra = await m.upsert({ buildId: 'build-a', relPath: 'assets/ui.js', bytes: a });
  const rb = await m.upsert({ buildId: 'build-b', relPath: 'assets/ui.js', bytes: b });

  assert.equal(ra.entry.path, 'build-a/assets/ui.js');
  assert.equal(rb.entry.path, 'build-b/assets/ui.js');
  assert.notEqual(ra.entry.sha256, rb.entry.sha256);
  assert.equal(ra.entry.sha256, sha(Buffer.from(a).toString('utf8')));
  assert.equal(ra.entry.bytes, 128);
  assert.equal(rb.entry.bytes, 128);
  assert.equal(m.size, 2);
  assert.equal(meter.totalContentBytes, 256);
});

test('网页构建核心与 Node crypto 的摘要逐字节一致', async () => {
  for (const size of [0, 1, 127, 128, 129, 4096]) {
    const bytes = new Uint8Array(size);
    for (let i = 0; i < size; i += 1) bytes[i] = (i * 131 + 17) & 0xff;
    const expected = crypto.createHash('sha256').update(Buffer.from(bytes)).digest('hex');
    assert.equal(await sha256Hex(bytes), expected, `size ${size}`);
  }
});

test('同名不同目录、字节完全相同的文件：摘要相同但资产标识与公开路径不同', async () => {
  const same = enc.encode('{"version":3,"file":"ui.js","names":[]}');
  const m = new PublishManifest();
  const x = await m.upsert({ buildId: 'build-a', relPath: 'assets/ui.js.map', bytes: same });
  const y = await m.upsert({ buildId: 'build-b', relPath: 'assets/ui.js.map', bytes: same });

  assert.equal(x.entry.sha256, y.entry.sha256);
  assert.notEqual(x.entry.assetId, y.entry.assetId);
  assert.notEqual(x.entry.path, y.entry.path);
  assert.equal(x.entry.revision, 1);
  assert.equal(y.entry.revision, 1);
});

test('第二轮：调换条目顺序不改变清单指纹', async () => {
  const m = new PublishManifest();
  for (const name of ['index.html', 'assets/ui.js', 'assets/ui.js.map']) {
    await m.upsert({ buildId: 'build-b', relPath: name, bytes: enc.encode(`content:${name}`) });
  }
  const before = m.fingerprint;
  m.reverseOrder();
  assert.equal(m.fingerprint, before, 'reverse 后指纹必须不变');
  const ids = m.order.slice();
  m.setOrder([ids[2], ids[0], ids[1]]);
  assert.equal(m.fingerprint, before, '任意置换后指纹必须不变');
  assert.deepEqual(m.list().map((e) => e.assetId), [ids[2], ids[0], ids[1]], '显示顺序跟随调换');
});

test('第二轮增量：只有变更文件的 128 字节进入内容摘要计算', async () => {
  const meter = new ByteMeter();
  const m = new PublishManifest({ meter });
  await m.upsert({ buildId: 'build-b', relPath: 'index.html', bytes: enc.encode('<h1>B</h1>') });
  await m.upsert({ buildId: 'build-b', relPath: 'assets/ui.js', bytes: ui128('b', 1) });
  await m.upsert({ buildId: 'build-b', relPath: 'assets/ui.js.map', bytes: enc.encode('{"version":3}') });
  const firstContent = meter.totalContentBytes;

  meter.resetRound();
  const before = m.fingerprint;
  const beforeAsset = m.list().find((e) => e.path === 'build-b/assets/ui.js').assetId;
  const beforeRevision = m.list().find((e) => e.path === 'build-b/assets/ui.js').revision;

  // 第二轮：只送一份 128 字节的修订文件；顺序也调换。
  const result = await m.upsert({ buildId: 'build-b', relPath: 'assets/ui.js', bytes: ui128('b', 2) });
  m.reverseOrder();

  const round = meter.snapshot();
  assert.equal(round.roundContentBytes, 128, '本轮内容字节必须恰好是变更文件的 128 字节');
  assert.equal(round.roundContentBytes, ui128('b', 2).byteLength);
  assert.equal(result.status, 'revised');
  assert.equal(result.entry.revision, beforeRevision + 1);
  assert.equal(result.entry.assetId, beforeAsset, '资产 ID 必须跨轮稳定');
  assert.equal(result.entry.bytes, 128, '长度不变');
  assert.notEqual(m.fingerprint, before, '内容变化必须反映到清单指纹');
  // 增量路径连元数据摘要都不需要：本轮只有一次内容摘要。
  assert.equal(round.roundMetaBytes, 0, '增量轮次不应再把元数据送入摘要');
  assert.equal(round.roundDigests, 1, '本轮只应发生一次摘要运算');
  assert.ok(firstContent > 128);
});

test('长度与显示名都不变时仍识别为新修订', async () => {
  const m = new PublishManifest();
  const v1 = ui128('b', 1);
  const v2 = ui128('b', 2);
  assert.equal(v1.byteLength, v2.byteLength);
  const first = await m.upsert({ buildId: 'build-b', relPath: 'assets/ui.js', bytes: v1, displayName: 'ui.js' });
  const second = await m.upsert({ buildId: 'build-b', relPath: 'assets/ui.js', bytes: v2, displayName: 'ui.js' });
  assert.equal(first.entry.bytes, second.entry.bytes);
  assert.equal(first.entry.displayName, second.entry.displayName);
  assert.notEqual(first.entry.sha256, second.entry.sha256);
  assert.equal(second.entry.revision, 2);
  assert.equal(second.status, 'revised');
});

test('同内容重复写入不递增修订号，也不改动清单指纹', async () => {
  const m = new PublishManifest();
  const bytes = ui128('b', 3);
  const first = await m.upsert({ buildId: 'build-b', relPath: 'assets/ui.js', bytes });
  const fp = m.fingerprint;
  const again = await m.upsert({ buildId: 'build-b', relPath: 'assets/ui.js', bytes });
  assert.equal(again.status, 'unchanged');
  assert.equal(again.entry.revision, first.entry.revision);
  assert.equal(m.fingerprint, fp);
});

test('对外视图只含相对路径、长度、摘要，且顺序稳定', async () => {
  const m = new PublishManifest();
  await m.upsert({ buildId: 'build-b', relPath: 'assets/ui.js', bytes: ui128('b', 1) });
  await m.upsert({ buildId: 'build-b', relPath: 'index.html', bytes: enc.encode('x') });
  const view = m.externalView();
  assert.deepEqual(view.map((v) => Object.keys(v).sort()), [
    ['bytes', 'path', 'sha256'],
    ['bytes', 'path', 'sha256'],
  ]);
  assert.deepEqual(view.map((v) => v.path), ['build-b/assets/ui.js', 'build-b/index.html']);
  const serialized = JSON.stringify(view);
  for (const forbidden of ['assetId', 'revision', 'buildId', 'displayName', 'salt']) {
    assert.equal(serialized.includes(forbidden), false, `对外视图不得泄漏 ${forbidden}`);
  }
});

test('删除条目后指纹回退到删除前状态，且修订历史保留', async () => {
  const m = new PublishManifest();
  const one = await m.upsert({ buildId: 'build-a', relPath: 'a.js', bytes: enc.encode('a') });
  const fpAfterOne = m.fingerprint;
  await m.upsert({ buildId: 'build-a', relPath: 'b.js', bytes: enc.encode('b') });
  assert.notEqual(m.fingerprint, fpAfterOne);
  m.remove('build-a/b.js');
  assert.equal(m.fingerprint, fpAfterOne);
  // 重新加回同路径同内容：资产 ID 与修订号都稳定（内容从未变化）。
  const readd = await m.upsert({ buildId: 'build-a', relPath: 'b.js', bytes: enc.encode('b') });
  const back = m.list().find((e) => e.path === 'build-a/b.js');
  assert.notEqual(back.assetId, one.assetId);
  assert.equal(readd.status, 'restored');
  assert.equal(readd.entry.assetId, back.assetId);
  assert.equal(readd.entry.revision, 1, '内容未变，回到原修订号');
  assert.equal(one.entry.revision, 1);
});

test('清单指纹与条目插入顺序无关', async () => {
  const files = [['x/1.js', '1'], ['x/2.js', '2'], ['x/3.js', '3']];
  const forward = new PublishManifest();
  const reverse = new PublishManifest();
  for (const [p, c] of files) await forward.upsert({ buildId: 'b', relPath: p, bytes: enc.encode(c) });
  for (const [p, c] of [...files].reverse()) await reverse.upsert({ buildId: 'b', relPath: p, bytes: enc.encode(c) });
  assert.equal(forward.fingerprint, reverse.fingerprint);
});

test('防御性校验：拒绝路径穿越、绝对路径、盘符、控制字符与超长输入', async () => {
  const m = new PublishManifest();
  const badPaths = [
    '../etc/passwd',
    'a/../../b',
    '/etc/passwd',
    'C:/Windows/system32',
    'a\\b.js',
    'a//b.js',
    './a.js',
    'a/./b.js',
    'bad\u0000.js',
    'bad\n.js',
    '',
    'x'.repeat(513),
  ];
  for (const p of badPaths) {
    assert.throws(() => normalizeRelPath(p), undefined, `应拒绝路径 ${JSON.stringify(p)}`);
  }
  assert.throws(() => normalizeBuildId('../evil'));
  assert.throws(() => normalizeBuildId('Bad Upper'));
  assert.throws(() => normalizeBuildId('x'.repeat(65)));
  assert.throws(() => normalizeDisplayName('a/b'));
  assert.throws(() => normalizeDisplayName('bad\u0001name'));
  assert.throws(() => normalizeDisplayName('x'.repeat(129)));
  await assert.rejects(() => m.upsert({ buildId: 'ok', relPath: 'a.js', bytes: 'not-bytes' }), TypeError);
  await assert.rejects(() => m.upsert({ buildId: 'ok', relPath: 'a.js', bytes: new Uint8Array([1, 2]), displayName: '../x' }), /显示名/);
});

test('摘要解析拒绝非法输入', () => {
  assert.throws(() => fromHex('zz'));
  assert.throws(() => fromHex('a'.repeat(63)));
  assert.throws(() => fromHex('g'.repeat(64)));
  assert.throws(() => fromHex(null));
  const ok = fromHex('0'.repeat(64));
  assert.equal(ok.byteLength, 32);
  assert.equal(toHex(ok), '0'.repeat(64));
});

test('性能：第二轮只读取变更文件时，摘要工作量与清单规模无关', async () => {
  const meter = new ByteMeter();
  const m = new PublishManifest({ meter });
  const big = new Uint8Array(64 * 1024).fill(7);
  const count = 200;
  for (let i = 0; i < count; i += 1) {
    await m.upsert({ buildId: 'perf', relPath: `chunk-${i}.bin`, bytes: big });
  }
  const firstContent = meter.totalContentBytes;
  assert.equal(firstContent, count * big.byteLength);

  meter.resetRound();
  const t0 = performance.now();
  await m.upsert({ buildId: 'perf', relPath: 'chunk-0.bin', bytes: ui128('b', 9) });
  const elapsed = performance.now() - t0;
  const round = meter.snapshot();
  assert.equal(round.roundContentBytes, 128, '第二轮只应对一份 128 字节求内容摘要');
  assert.ok(elapsed < 500, `增量轮次应当很快，实测 ${elapsed.toFixed(2)}ms`);
});
