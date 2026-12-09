// Build the public site from a synthetic sample JSON bundle.
// Usage: node scripts/build-public.mjs [input.json] [outDir]

import { readFile, writeFile, mkdir } from 'node:fs/promises';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { renderPage } from '../lib/synthesize.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const repoRoot = join(here, '..');

const inputPath = resolve(process.argv[2] ?? join(repoRoot, 'data', 'proofs.sample.json'));
const outDir = resolve(process.argv[3] ?? join(repoRoot, 'site'));

const sample = JSON.parse(await readFile(inputPath, 'utf8'));
const html = renderPage(sample);

await mkdir(outDir, { recursive: true });
const outputPath = join(outDir, 'index.html');
await writeFile(outputPath, html, 'utf8');

console.log(
  `[build] ${sample.entries.length} entries / ${sample.volumes.length} volumes -> ${outputPath}`,
);
console.log(`[build] public HTML size: ${Buffer.byteLength(html, 'utf8')} UTF-8 bytes`);
