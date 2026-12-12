import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

export const BLOCK_BYTES = 4096;
export const REVISION_ORDER = ['R1', 'R2'];
export const REVISIONS = Object.freeze({
  R1: Object.freeze({
    rev: 'R1',
    generation: 1,
    publishedAt: '2026-12-01T09:00:00.000Z',
    layoutId: 'LAY-R1-0001',
  }),
  R2: Object.freeze({
    rev: 'R2',
    generation: 2,
    publishedAt: '2026-12-12T09:00:00.000Z',
    layoutId: 'LAY-R2-0002',
  }),
});

const CELLS = [
  { slot: 'A1', ink: '#1f6feb' },
  { slot: 'B2', ink: '#2ea043' },
  { slot: 'C3', ink: '#d29922' },
];

export function isKnownRevision(rev) {
  return Object.hasOwn(REVISIONS, rev);
}

export function sha256Hex(bytes) {
  return createHash('sha256').update(bytes).digest('hex');
}

function padToBlock(buffer) {
  if (buffer.length > BLOCK_BYTES) {
    throw new Error(`块内容 ${buffer.length} 字节，超过 ${BLOCK_BYTES} 字节上限`);
  }
  const out = Buffer.alloc(BLOCK_BYTES, 0x20);
  buffer.copy(out, 0);
  return out;
}

function jsonBlock(value) {
  return padToBlock(Buffer.from(JSON.stringify(value), 'utf8'));
}

export function makeLayoutBlock(rev) {
  const meta = REVISIONS[rev];
  if (!meta) throw new Error(`未知修订号: ${rev}`);
  return jsonBlock({
    kind: 'layout',
    rev: meta.rev,
    generation: meta.generation,
    layoutId: meta.layoutId,
    masthead: '印版站 · 校签',
    cells: CELLS,
    issued: meta.publishedAt,
  });
}

export function makeVerifyBlock(rev, layoutBytes) {
  const meta = REVISIONS[rev];
  if (!meta) throw new Error(`未知修订号: ${rev}`);
  if (!layoutBytes || layoutBytes.length !== BLOCK_BYTES) {
    throw new Error('校验块只能锚定 4096 字节的版式块');
  }
  return jsonBlock({
    kind: 'verify',
    rev: meta.rev,
    generation: meta.generation,
    alg: 'SHA-256',
    layoutId: meta.layoutId,
    layoutBytes: BLOCK_BYTES,
    layoutSha256: sha256Hex(layoutBytes),
    issued: meta.publishedAt,
  });
}

export function parseBlockBytes(bytes) {
  const text = Buffer.from(bytes).toString('utf8').replace(/\s+$/u, '');
  return JSON.parse(text);
}

export function makeRelease(rev) {
  const layout = makeLayoutBlock(rev);
  const verify = makeVerifyBlock(rev, layout);
  return {
    rev,
    generation: REVISIONS[rev].generation,
    layout,
    verify,
    manifest: {
      rev,
      generation: REVISIONS[rev].generation,
      layoutBytes: layout.length,
      verifyBytes: verify.length,
      layoutSha256: sha256Hex(layout),
      verifySha256: sha256Hex(verify),
    },
  };
}

export function blockPaths(rev) {
  return {
    layout: `${rev}.layout.bin`,
    verify: `${rev}.verify.bin`,
  };
}

/**
 * 将两代发布物写入目录。发布物一旦写入即不可拆分：
 * 每个修订号的版式块与校验块一一配对，校验块锚定版式块的 SHA-256。
 */
export function writeReleases(dir) {
  fs.mkdirSync(dir, { recursive: true });
  const manifests = [];
  for (const rev of REVISION_ORDER) {
    const release = makeRelease(rev);
    const paths = blockPaths(rev);
    fs.writeFileSync(path.join(dir, paths.layout), release.layout);
    fs.writeFileSync(path.join(dir, paths.verify), release.verify);
    manifests.push(release.manifest);
  }
  const manifest = {
    blockBytes: BLOCK_BYTES,
    generations: manifests,
  };
  fs.writeFileSync(path.join(dir, 'manifest.json'), JSON.stringify(manifest, null, 2) + '\n');
  return manifest;
}

export function ensureReleases(dir) {
  const expected = [];
  for (const rev of REVISION_ORDER) {
    const paths = blockPaths(rev);
    expected.push(path.join(dir, paths.layout), path.join(dir, paths.verify));
  }
  const allPresent = expected.every((file) => {
    try {
      return fs.statSync(file).size === BLOCK_BYTES;
    } catch {
      return false;
    }
  });
  if (!allPresent) {
    return writeReleases(dir);
  }
  return null;
}
