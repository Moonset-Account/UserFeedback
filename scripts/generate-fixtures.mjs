// Regenerate all synthetic input files from the shared deterministic factory.
// Run: node scripts/generate-fixtures.mjs
// No network access, no external assets.
import { writeFileSync, mkdirSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createLegendSet, createBoundarySet, createBuggyExport } from '../src/core/synthetic-fixtures.js';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
mkdirSync(resolve(root, 'data'), { recursive: true });
mkdirSync(resolve(root, 'samples'), { recursive: true });

function writeJson(relPath, value) {
  const target = resolve(root, relPath);
  writeFileSync(target, `${JSON.stringify(value, null, 2)}\n`, 'utf8');
  const bytes = Buffer.byteLength(JSON.stringify(value));
  console.log(`wrote ${relPath} (${value.fragments?.length ?? 0} fragments, ${bytes} bytes JSON)`);
}

function writeText(relPath, value) {
  const target = resolve(root, relPath);
  writeFileSync(target, value, 'utf8');
  console.log(`wrote ${relPath} (${Buffer.byteLength(value)} bytes SVG)`);
}

const set32 = createLegendSet(32);
const set45 = createLegendSet(45);
const boundary = createBoundarySet();
const perf500 = createLegendSet(500, { seed: 20261209 + 1 });

writeJson('data/legends-32.json', set32);
writeJson('data/legends-45.json', set45);
writeJson('data/boundary.json', boundary);
writeJson('data/perf-500.json', perf500);

writeText('samples/buggy-export-32.svg', createBuggyExport(set32));
writeText('samples/buggy-export-45.svg', createBuggyExport(set45));

console.log('fixture generation complete');
