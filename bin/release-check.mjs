#!/usr/bin/env node
// Offline CLI wrapper around releaseCheck.
// Input: a JSON file containing the same object shape as releaseCheck().
// Output: the decision object as pretty JSON.
// Exit codes: 0 allowed | 2 blocked or impossible | 1 usage/validation error.

import { readFile } from 'node:fs/promises';
import { releaseCheck } from '../src/check.mjs';

async function main() {
  const [file] = process.argv.slice(2);
  if (!file) {
    process.stderr.write('usage: release-check <schema.json>\n');
    process.exit(1);
  }
  let input;
  try {
    input = JSON.parse(await readFile(file, 'utf8'));
  } catch (err) {
    process.stderr.write(`failed to read input: ${err.message}\n`);
    process.exit(1);
  }

  let result;
  try {
    result = releaseCheck(input);
  } catch (err) {
    process.stderr.write(`validation error: ${err.message}\n`);
    process.exit(1);
  }

  process.stdout.write(`${JSON.stringify(result, null, 2)}\n`);
  process.exit(result.status === 'allowed' ? 0 : 2);
}

main();
