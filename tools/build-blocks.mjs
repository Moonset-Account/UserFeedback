#!/usr/bin/env node
/**
 * 生成两代发布物与每页入口。
 *
 * 产物：
 *   public/releases/R1.layout.bin  4096 字节
 *   public/releases/R1.verify.bin  4096 字节
 *   public/releases/R2.layout.bin  4096 字节
 *   public/releases/R2.verify.bin  4096 字节
 *   public/releases/manifest.json  发布清单（验收/测试用）
 *   public/entry/R1/index.html     入口页，修订号烘焙进页面
 *   public/entry/R2/index.html
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  BLOCK_BYTES,
  REVISION_ORDER,
  REVISIONS,
  blockPaths,
  writeReleases,
} from '../lib/blocks.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const PUBLIC_DIR = path.join(ROOT, 'public');
const RELEASE_DIR = path.join(PUBLIC_DIR, 'releases');
const TEMPLATE_PATH = path.join(ROOT, 'tools', 'entry-template.html');

export function buildSite({ publicDir = PUBLIC_DIR, releaseDir = RELEASE_DIR } = {}) {
  const manifest = writeReleases(releaseDir);
  const template = fs.readFileSync(TEMPLATE_PATH, 'utf8');

  // 入口页与测试共用同一份校验核心，避免“页面实现”和“测试实现”漂移。
  const coreSource = path.join(PUBLIC_DIR, 'core.mjs');
  const coreTarget = path.join(publicDir, 'core.mjs');
  if (path.resolve(coreSource) !== path.resolve(coreTarget)) {
    fs.mkdirSync(publicDir, { recursive: true });
    fs.copyFileSync(coreSource, coreTarget);
  }

  for (const generation of manifest.generations) {
    const meta = REVISIONS[generation.rev];
    if (!meta) throw new Error(`清单包含未知修订号 ${generation.rev}`);
    const entry = {
      rev: generation.rev,
      generation: generation.generation,
      layoutId: meta.layoutId,
      issued: meta.publishedAt,
      blockBytes: BLOCK_BYTES,
      catalog: {
        generation: generation.generation,
        layoutSha256: generation.layoutSha256,
        verifySha256: generation.verifySha256,
      },
    };
    const entryJson = JSON.stringify(entry).replaceAll('<', '\\u003c');
    const html = template
      .replaceAll('__REV__', generation.rev)
      .replaceAll('__GEN__', String(generation.generation))
      .replaceAll('__LAYOUT_ID__', meta.layoutId)
      .replaceAll('__ISSUED__', meta.publishedAt)
      .replaceAll('__ENTRY_JSON__', entryJson);

    const entryDir = path.join(publicDir, 'entry', generation.rev);
    fs.mkdirSync(entryDir, { recursive: true });
    fs.writeFileSync(path.join(entryDir, 'index.html'), html);
  }

  for (const rev of REVISION_ORDER) {
    const files = blockPaths(rev);
    for (const file of [files.layout, files.verify]) {
      const fullPath = path.join(releaseDir, file);
      const size = fs.statSync(fullPath).size;
      if (size !== BLOCK_BYTES) {
        throw new Error(`${file} 实际 ${size} 字节，应为 ${BLOCK_BYTES} 字节`);
      }
    }
  }

  return manifest;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const manifest = buildSite();
  const rows = manifest.generations
    .map(
      (generation) =>
        `  ${generation.rev}: 第 ${generation.generation} 代 · ` +
        `版式 ${generation.layoutBytes}B · 校验 ${generation.verifyBytes}B`,
    )
    .join('\n');
  console.log('印版站发布物已生成：');
  console.log(rows);
  console.log(`  目录: ${path.relative(ROOT, RELEASE_DIR)}/`);
}
