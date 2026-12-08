/**
 * 生成全部场景会用到的合成 64 字节块文件到 tiles/。
 * 文件名与 HttpTileSource.urlFor / tileRelativePath 严格一致：
 *   tiles/x<x>_y<y>_v<version>.bin
 * 只生成两个内置场景中被请求过的 (坐标,版本) 对；幂等。
 *
 * 用法：node tools/generate-tiles.js [rootDir]
 */

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { makeTileBytes, tileRelativePath } from '../src/core/tiles.js';
import { SCENARIOS } from '../src/core/scenarios.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
export const DEFAULT_ROOT = path.resolve(__dirname, '..');

export function collectTilePairs(scenarios = SCENARIOS) {
  const seen = new Map(); // relativePath -> { coord, version }
  for (const scenario of scenarios) {
    for (const round of scenario.rounds) {
      for (const req of round.requests) {
        const rel = tileRelativePath(req.coord, req.version);
        if (!seen.has(rel)) seen.set(rel, { coord: req.coord, version: req.version, path: rel });
      }
    }
  }
  return [...seen.values()];
}

export function generateTiles({ rootDir = DEFAULT_ROOT, verbose = true } = {}) {
  const tilesDir = path.join(rootDir, 'tiles');
  fs.mkdirSync(tilesDir, { recursive: true });

  const pairs = collectTilePairs();
  const manifest = {
    tileByteLength: 64,
    count: pairs.length,
    totalBytes: 0,
    files: [],
  };

  for (const { coord, version, path: rel } of pairs) {
    const bytes = makeTileBytes(coord.x, coord.y, version);
    const abs = path.join(rootDir, rel);
    fs.mkdirSync(path.dirname(abs), { recursive: true });
    fs.writeFileSync(abs, bytes);
    manifest.totalBytes += bytes.length;
    manifest.files.push({
      path: rel,
      x: coord.x,
      y: coord.y,
      version,
      bytes: bytes.length,
    });
  }

  fs.writeFileSync(path.join(tilesDir, 'manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`);
  if (verbose) {
    console.log(`[generate-tiles] 写入 ${pairs.length} 个块文件，共 ${manifest.totalBytes} 字节 -> ${tilesDir}`);
  }
  return manifest;
}

function isMain() {
  const entry = process.argv[1] ? path.resolve(process.argv[1]) : '';
  return entry === fileURLToPath(import.meta.url);
}

if (isMain()) {
  const rootDir = process.argv[2] ? path.resolve(process.argv[2]) : DEFAULT_ROOT;
  generateTiles({ rootDir });
}
