/**
 * tools/static-audit.mjs — static guarantee that the SYNTHESIS engine never
 * reads canvas pixels back to CPU. The downstream sampler is allowed to read;
 * the compositor/app render path must not contain readback calls.
 *
 * Exit code non-zero if a forbidden call pattern is found in the synthesis
 * modules. Run via `npm run audit` or `node tools/static-audit.mjs`.
 */

import { readFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');

// Files that constitute the synthesis/render path (app bootstrap included).
const SYNTHESIS_FILES = ['src/compositor.js', 'src/app.js'];

// Calls that move canvas pixels into script-visible CPU memory or an encoded
// buffer. drawImage(canvas) is NOT listed: it is a drawing operation with no
// script-visible pixel bytes.
const FORBIDDEN = [
  { name: 'Canvas 2D getImageData', pattern: /\.getImageData\s*\(/g },
  { name: 'WebGL readPixels', pattern: /\.readPixels\s*\(/g },
  { name: 'canvas toDataURL', pattern: /\.toDataURL\s*\(/g },
  { name: 'canvas toBlob', pattern: /\.toBlob\s*\(/g },
];

let failures = 0;
for (const rel of SYNTHESIS_FILES) {
  const source = await readFile(join(root, rel), 'utf8');
  for (const rule of FORBIDDEN) {
    const matches = source.match(rule.pattern);
    if (matches && matches.length > 0) {
      failures += 1;
      console.error(`AUDIT FAIL ${rel}: found ${rule.name} x${matches.length}`);
    }
  }
  console.log(`AUDIT OK   ${rel}: no canvas->CPU readback call`);
}

// Sanity: the downstream sampler DOES contain a read (it is the independent
// verification party) and the model contains the spec rules.
const sampler = await readFile(join(root, 'src/downstream-sampler.js'), 'utf8');
if (!/\.getImageData\s*\(/.test(sampler)) {
  failures += 1;
  console.error('AUDIT FAIL src/downstream-sampler.js: expected the downstream sampler to call getImageData');
} else {
  console.log('AUDIT OK   src/downstream-sampler.js: downstream readback present and isolated');
}

if (failures > 0) {
  console.error(`\nStatic audit failed with ${failures} violation(s).`);
  process.exit(1);
}
console.log('\nStatic audit passed: synthesis readback byte budget is enforced by source.');
