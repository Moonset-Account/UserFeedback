#!/usr/bin/env node
// JSON command-line entry for the multicast-tree fragmenter.
//
// Usage:
//   node bin/multicast-fragmenter.mjs request.json
//   cat request.json | node bin/multicast-fragmenter.mjs
//
// Prints the solver result as JSON (per-edge boundaries, fragments, costs and
// the uniform-min-cap baseline). Input is the same request object documented
// in README.md. Offline only; no dependencies.

import { readFile } from 'node:fs/promises';
import { solveMulticastTree, FragmenterError } from '../src/index.js';

async function main() {
  let raw;
  const fileArg = process.argv[2];
  if (fileArg) {
    try {
      raw = await readFile(fileArg, 'utf8');
    } catch (err) {
      process.stderr.write(`cannot read input file ${fileArg}: ${err.message}\n`);
      process.exit(2);
    }
  } else {
    raw = await new Promise((resolve, reject) => {
      let data = '';
      process.stdin.setEncoding('utf8');
      process.stdin.on('data', (chunk) => { data += chunk; });
      process.stdin.on('end', () => resolve(data));
      process.stdin.on('error', reject);
    });
  }

  let request;
  try {
    request = JSON.parse(raw);
  } catch (err) {
    process.stderr.write(`invalid JSON request: ${err.message}\n`);
    process.exit(2);
  }

  try {
    const result = solveMulticastTree(request);
    process.stdout.write(`${JSON.stringify(result, null, 2)}\n`);
  } catch (err) {
    if (err instanceof FragmenterError) {
      process.stderr.write(`${err.code}: ${err.message}\n`);
      process.exit(1);
    }
    throw err;
  }
}

main().catch((err) => {
  process.stderr.write(`unexpected error: ${err?.stack ?? err}\n`);
  process.exit(1);
});
