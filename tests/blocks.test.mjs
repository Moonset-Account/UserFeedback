import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { BLOCK_BYTES, verifyPair, sha256Hex } from '../public/core.mjs';
import {
  REVISION_ORDER,
  REVISIONS,
  makeRelease,
  makeLayoutBlock,
  makeVerifyBlock,
  blockPaths,
  parseBlockBytes,
  writeReleases,
  ensureReleases,
} from '../lib/blocks.mjs';

function tmpDir() {
  return fs.mkdtempSync(path.join(os.tmpdir(), 'press-blocks-'));
}

async function pair(rev) {
  const release = makeRelease(rev);
  return {
    release,
    layoutBytes: new Uint8Array(release.layout),
    verifyBytes: new Uint8Array(release.verify),
  };
}

test('每代发布物固定为两个 4096 字节块', () => {
  for (const rev of REVISION_ORDER) {
    const release = makeRelease(rev);
    assert.equal(release.layout.length, BLOCK_BYTES, `${rev} 版式块`);
    assert.equal(release.verify.length, BLOCK_BYTES, `${rev} 校验块`);
    assert.equal(release.manifest.layoutBytes, BLOCK_BYTES);
    assert.equal(release.manifest.verifyBytes, BLOCK_BYTES);
    assert.equal(release.layout.length + release.verify.length, 8192);
  }
});

test('校验块锚定版式块摘要，且清单与块一致', async () => {
  for (const rev of REVISION_ORDER) {
    const { release, layoutBytes, verifyBytes } = await pair(rev);
    const result = await verifyPair({
      layoutBytes,
      verifyBytes,
      entryRev: rev,
      catalogEntry: release.manifest,
    });
    assert.equal(result.ok, true, `${rev} 应通过：${JSON.stringify(result.errors)}`);
    assert.equal(result.rev, rev);
    assert.equal(result.generation, REVISIONS[rev].generation);
    assert.equal(result.layoutSha256, release.manifest.layoutSha256);
    assert.equal(result.verifySha256, release.manifest.verifySha256);
  }
});

test('跨代拼装被拒绝：R1 入口 + R2 块', async () => {
  const r1 = await pair('R1');
  const r2 = await pair('R2');
  const result = await verifyPair({
    layoutBytes: r2.layoutBytes,
    verifyBytes: r2.verifyBytes,
    entryRev: 'R1',
    catalogEntry: r1.release.manifest,
  });
  assert.equal(result.ok, false);
  const codes = result.errors.map((e) => e.code);
  assert.ok(codes.includes('ENTRY_REV_MISMATCH'), JSON.stringify(codes));
  assert.ok(codes.includes('CATALOG_LAYOUT_HASH_MISMATCH'), JSON.stringify(codes));
});

test('同代不同块的混装被拒绝：R2 版式 + R1 校验', async () => {
  const r1 = await pair('R1');
  const r2 = await pair('R2');
  const result = await verifyPair({
    layoutBytes: r2.layoutBytes,
    verifyBytes: r1.verifyBytes,
    entryRev: 'R2',
    catalogEntry: r2.release.manifest,
  });
  assert.equal(result.ok, false);
  const codes = result.errors.map((e) => e.code);
  assert.ok(codes.includes('PAIR_REV_MISMATCH'), JSON.stringify(codes));
  assert.ok(codes.includes('LAYOUT_HASH_MISMATCH'), JSON.stringify(codes));
});

test('篡改单个字节也会被摘要拒绝', async () => {
  const { release, layoutBytes, verifyBytes } = await pair('R2');
  const tampered = Uint8Array.from(layoutBytes);
  const text = Buffer.from(tampered).toString('utf8');
  const at = text.indexOf('#2ea043');
  assert.ok(at > 0, '样本中应存在可定位的版式单元色值');
  tampered[at + 1] = '3'.charCodeAt(0); // 仍是合法 JSON，但内容已变
  const result = await verifyPair({
    layoutBytes: tampered,
    verifyBytes,
    entryRev: 'R2',
    catalogEntry: release.manifest,
  });
  assert.equal(result.ok, false);
  const codes = result.errors.map((e) => e.code);
  assert.ok(codes.includes('LAYOUT_HASH_MISMATCH'), JSON.stringify(codes));
  assert.ok(!codes.includes('LAYOUT_JSON'), JSON.stringify(codes));
});

test('块长度边界：4095 / 4097 / 空块均拒绝', async () => {
  const { release, layoutBytes, verifyBytes } = await pair('R1');
  for (const [label, bytes] of [
    ['4095', layoutBytes.subarray(0, BLOCK_BYTES - 1)],
    ['4097', new Uint8Array([...layoutBytes, 0])],
    ['空块', new Uint8Array(0)],
  ]) {
    const result = await verifyPair({
      layoutBytes: bytes,
      verifyBytes,
      entryRev: 'R1',
      catalogEntry: release.manifest,
    });
    assert.equal(result.ok, false, `${label} 应被拒绝`);
    assert.equal(result.errors[0].code, 'LAYOUT_SIZE', label);
  }
});

test('校验块越界同样拒绝，且不产生摘要比对', async () => {
  const { release, layoutBytes, verifyBytes } = await pair('R1');
  const result = await verifyPair({
    layoutBytes,
    verifyBytes: verifyBytes.subarray(0, BLOCK_BYTES - 1),
    entryRev: 'R1',
    catalogEntry: release.manifest,
  });
  assert.equal(result.ok, false);
  assert.deepEqual(result.errors.map((e) => e.code), ['VERIFY_SIZE']);
});

test('未知修订号无法生成发布物', () => {
  assert.throws(() => makeLayoutBlock('R3'), /未知修订号/);
  assert.throws(() => makeVerifyBlock('R3', makeLayoutBlock('R1')), /未知修订号/);
});

test('块内容为合法 JSON 且以空格填充到 4096 字节', () => {
  const release = makeRelease('R1');
  for (const bytes of [release.layout, release.verify]) {
    assert.equal(bytes.length, BLOCK_BYTES);
    const text = Buffer.from(bytes).toString('utf8');
    assert.equal(text.at(-1), ' ');
    const parsed = parseBlockBytes(bytes);
    assert.equal(parsed.rev, 'R1');
  }
  const layout = parseBlockBytes(release.layout);
  assert.equal(layout.kind, 'layout');
  assert.equal(layout.cells.length, 3);
  const verify = parseBlockBytes(release.verify);
  assert.equal(verify.kind, 'verify');
  assert.equal(verify.layoutBytes, BLOCK_BYTES);
});

test('两代摘要互不相同', async () => {
  const r1 = makeRelease('R1');
  const r2 = makeRelease('R2');
  assert.notEqual(r1.manifest.layoutSha256, r2.manifest.layoutSha256);
  assert.notEqual(r1.manifest.verifySha256, r2.manifest.verifySha256);
  // 校验块摘要本身也由 SHA-256 得到，长度固定
  assert.match(r1.manifest.layoutSha256, /^[0-9a-f]{64}$/);
});

test('writeReleases 落盘为 4096 字节 ×4 + manifest', () => {
  const dir = tmpDir();
  try {
    const manifest = writeReleases(dir);
    for (const rev of REVISION_ORDER) {
      const paths = blockPaths(rev);
      assert.equal(fs.statSync(path.join(dir, paths.layout)).size, BLOCK_BYTES);
      assert.equal(fs.statSync(path.join(dir, paths.verify)).size, BLOCK_BYTES);
    }
    const onDisk = JSON.parse(fs.readFileSync(path.join(dir, 'manifest.json'), 'utf8'));
    assert.deepEqual(onDisk, manifest);
    assert.equal(onDisk.blockBytes, BLOCK_BYTES);
    assert.equal(onDisk.generations.length, 2);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('ensureReleases 只在缺块时重建', () => {
  const dir = tmpDir();
  try {
    assert.ok(ensureReleases(dir), '首次应写入');
    assert.equal(ensureReleases(dir), null, '完整时不应重建');
    fs.writeFileSync(path.join(dir, 'R1.layout.bin'), Buffer.alloc(10, 0x20));
    assert.ok(ensureReleases(dir), '尺寸非法时应重建');
    assert.equal(fs.statSync(path.join(dir, 'R1.layout.bin')).size, BLOCK_BYTES);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('sha256Hex 与 Node 内置实现一致', async () => {
  const { createHash } = await import('node:crypto');
  const sample = Buffer.from('印版站 synthetic plate', 'utf8');
  const expected = createHash('sha256').update(sample).digest('hex');
  assert.equal(await sha256Hex(new Uint8Array(sample)), expected);
});
