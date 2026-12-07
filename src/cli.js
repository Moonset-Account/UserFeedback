#!/usr/bin/env node
// Command-line entry point for the enumeration planner.
//
//   node src/cli.js demo                      # built-in synthetic showcase
//   node src/cli.js demo --json               # full JSON report
//   node src/cli.js --addresses 000,001,010,100 --min 1 --max 2
//   node src/cli.js --input case.json         # JSON file with planner options
//
// All inputs are local synthetic data; the CLI performs no network access.

import { readFile } from 'node:fs/promises';
import { planEnumeration } from './index.js';

const DEMO_OPTIONS = {
  name: 'golden-2bit-four-addresses-bounds-1..2',
  addresses: ['00', '01', '10', '11'],
  minDevices: 1,
  maxDevices: 2,
  cost: { model: 'trie-distance', windowCost: 1, bitCost: 1 },
};

function parseFlags(argv) {
  const flags = { _: [] };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--json') {
      flags.json = true;
    } else if (arg.startsWith('--')) {
      const key = arg.slice(2);
      const next = argv[i + 1];
      if (next === undefined || next.startsWith('--')) {
        flags[key] = true;
      } else {
        flags[key] = next;
        i += 1;
      }
    } else {
      flags._.push(arg);
    }
  }
  return flags;
}

function costFromFlags(flags) {
  const model = flags.model ?? 'trie-distance';
  const cost = { model };
  if (flags.window !== undefined) cost.windowCost = Number(flags.window);
  if (flags.bit !== undefined) cost.bitCost = Number(flags.bit);
  return cost;
}

function formatObservation(observation) {
  if (observation.type === 'empty') return 'empty';
  if (observation.type === 'collision') return 'collision';
  return `single(${observation.address})`;
}

function renderTree(node, indent = 0) {
  const pad = '  '.repeat(indent);
  if (node.leaf === true) return `${pad}leaf\n`;
  const lines = [`${pad}query ${JSON.stringify(node.query)}  (node worst cost ${node.cost})\n`];
  for (const branch of node.branches) {
    lines.push(
      `${pad}  -- ${formatObservation(branch.observation)} -> edge cost ${branch.edgeCost}:\n`,
    );
    lines.push(renderTree(branch.child, indent + 3));
  }
  return lines.join('');
}

function renderTrace(trace) {
  const lines = [];
  lines.push(
    `Slowest instance: online addresses [${trace.instance.addresses.join(', ')}] ` +
      `(mask ${trace.instance.mask}); total cost ${trace.totalCost}`,
  );
  lines.push('');
  lines.push(
    [
      'round',
      'prefix',
      'prev',
      'shared',
      'switch',
      'window',
      'roundCost',
      'observation',
      'cumulative',
    ]
      .map((h, i) => h.padEnd(i === 7 ? 18 : 10))
      .join(''),
  );
  for (const row of trace.rounds) {
    lines.push(
      [
        String(row.round),
        row.prefix === '' ? '""' : row.prefix,
        row.previousPrefix === null ? '-' : row.previousPrefix === '' ? '""' : row.previousPrefix,
        String(row.sharedBits),
        row.switchCost === null ? '-' : String(row.switchCost),
        row.windowCost === null ? '-' : String(row.windowCost),
        String(row.roundCost),
        formatObservation(row.observation),
        String(row.cumulativeCost),
      ]
        .map((cell, i) => cell.padEnd(i === 7 ? 18 : 10))
        .join(''),
    );
  }
  lines.push('');
  lines.push(
    `Termination: ${trace.termination.reason} ` +
      `(observation-only candidates=${trace.termination.observationOnlyCandidateCount}, ` +
      `upperBoundDecisive=${trace.termination.upperBoundDecisive}, ` +
      `lowerBoundDecisive=${trace.termination.lowerBoundDecisive})`,
  );
  return lines.join('\n');
}

export function renderTextReport(plan, title) {
  const out = [];
  out.push(`=== Adaptive prefix enumeration planner ===`);
  if (title) out.push(`Case: ${title}`);
  out.push(`Addresses (${plan.addresses.length}): ${plan.addresses.join(' ')}`);
  out.push(
    `Device-count bounds: min=${plan.minDevices} max=${plan.maxDevices}; ` +
      `cost model=${plan.costModel.model}`,
  );
  out.push(
    `Legal online sets: ${plan.verification.legalInstanceCount}; ` +
      `DP optimal worst cost: ${plan.optimalWorstCost}; ` +
      `exhaustive tree execution max: ${plan.verification.exhaustiveMaxCost} ` +
      `(match=${plan.verification.optimalMatchesExhaustive}); ` +
      `slowest tied instances: ${plan.verification.slowestInstanceCount}`,
  );
  out.push('');
  out.push('Optimal query tree:');
  out.push(renderTree(plan.tree));
  out.push('Per-round observations of one slowest instance (for verification):');
  out.push(renderTrace(plan.slowest));
  return out.join('\n');
}

async function main() {
  const flags = parseFlags(process.argv.slice(2));
  let options;
  let title;

  if (flags._[0] === 'demo') {
    options = { ...DEMO_OPTIONS };
    title = DEMO_OPTIONS.name;
  } else if (flags.input) {
    const raw = await readFile(flags.input, 'utf8');
    options = JSON.parse(raw);
    title = options.name ?? flags.input;
    delete options.name;
  } else if (flags.addresses) {
    options = {
      addresses: String(flags.addresses).split(',').map((s) => s.trim()).filter(Boolean),
      minDevices: flags.min !== undefined ? Number(flags.min) : undefined,
      maxDevices: flags.max !== undefined ? Number(flags.max) : undefined,
      cost: costFromFlags(flags),
    };
    title = 'command-line case';
  } else {
    process.stderr.write(
      [
        'Usage:',
        '  node src/cli.js demo [--json]',
        '  node src/cli.js --addresses 000,001 [--min 1] [--max 2] [--model trie-distance|suffix-resend|flat] [--window 1] [--bit 1] [--json]',
        '  node src/cli.js --input case.json [--json]',
      ].join('\n') + '\n',
    );
    process.exitCode = 2;
    return;
  }

  const plan = planEnumeration(options);
  if (flags.json) {
    process.stdout.write(JSON.stringify(plan, null, 2) + '\n');
  } else {
    process.stdout.write(renderTextReport(plan, title) + '\n');
  }
}

// Only run main when invoked directly (tests import the renderer).
if (import.meta.url === `file://${process.argv[1]}`) {
  main().catch((error) => {
    process.stderr.write(`planner failed: ${error.message}\n`);
    process.exitCode = 1;
  });
}
