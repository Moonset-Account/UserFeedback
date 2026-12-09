// Verify and report the group-identifier byte budget against the canonical
// 37-paragraph synthetic sample. Exits non-zero if the题面 numbers do not
// hold for the shipped sample and the implemented schemes.

import { readFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { buildDisplayPlan } from '../lib/synthesize.mjs';
import {
  CANONICAL_PARAGRAPH_COUNT,
  CANONICAL_LEGACY_BYTES,
  CANONICAL_COMPACT_BUDGET_BYTES,
} from '../lib/budget.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const samplePath = join(here, '..', '..', 'data', 'proofs.sample.json');
const sample = JSON.parse(await readFile(samplePath, 'utf8'));

const { ordered, budget } = buildDisplayPlan(sample);

console.log('Identifier budget accounting (canonical synthetic sample)');
console.log('-----------------------------------------------------------');
console.log(`paragraphs in interleaved page order : ${budget.count}`);
console.log(`legacy ids per identifier (bytes)     : ${budget.legacyPerIdentifierBytes}`);
console.log(`legacy scheme total (UTF-8 bytes)      : ${budget.legacyBytes}`);
console.log(`compact tokens                        : ${budget.compact.join(' ')}`);
console.log(`compact scheme total (UTF-8 bytes)    : ${budget.compactBytes}`);
console.log(`budget reserved for compact ids       : ${CANONICAL_COMPACT_BUDGET_BYTES}`);
console.log(`legacy baseline quoted in the brief   : ${CANONICAL_LEGACY_BYTES}`);

const failures = [];
if (budget.count !== CANONICAL_PARAGRAPH_COUNT) {
  failures.push(`expected ${CANONICAL_PARAGRAPH_COUNT} paragraphs, got ${budget.count}`);
}
if (budget.legacyBytes !== CANONICAL_LEGACY_BYTES) {
  failures.push(`legacy bytes ${budget.legacyBytes} !== brief baseline ${CANONICAL_LEGACY_BYTES}`);
}
if (budget.compactBytes !== CANONICAL_COMPACT_BUDGET_BYTES) {
  failures.push(`compact bytes ${budget.compactBytes} !== budget ${CANONICAL_COMPACT_BUDGET_BYTES}`);
}
if (budget.compact.some((token) => Buffer.byteLength(token, 'utf8') !== 1)) {
  failures.push('every canonical compact token must be exactly one UTF-8 byte');
}
if (new Set(budget.compact).size !== budget.compact.length) {
  failures.push('compact tokens are not unique');
}

if (failures.length) {
  console.error('\nBUDGET CHECK FAILED:');
  for (const failure of failures) console.error(`  - ${failure}`);
  process.exit(1);
}
console.log('\nBUDGET CHECK OK: 1554 legacy bytes -> 37 compact bytes (37 one-byte tokens).');
