// CLI smoke tests: execute src/cli.js as a real subprocess on synthetic data.

import { describe, test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const here = path.dirname(fileURLToPath(import.meta.url));
const cli = path.resolve(here, '..', 'src', 'cli.js');
const node = process.execPath;

function runCli(args) {
  return execFileSync(node, [cli, ...args], {
    encoding: 'utf8',
    cwd: path.resolve(here, '..'),
    timeout: 30000,
  });
}

describe('src/cli.js', () => {
  test('demo renders the golden report with the slowest trace', () => {
    const out = runCli(['demo']);
    assert.match(out, /DP optimal worst cost: 5/);
    assert.match(out, /Optimal query tree:/);
    assert.match(out, /Slowest instance: online addresses \[00\]/);
    assert.match(out, /single\(00\)/);
    assert.match(out, /empty/);
    assert.match(out, /upperBoundDecisive=false/); // slowest {00} path is observation-unique
  });

  test('demo --json emits a parseable report', () => {
    const out = runCli(['demo', '--json']);
    const report = JSON.parse(out);
    assert.equal(report.optimalWorstCost, 5);
    assert.equal(report.addresses.join(','), '00,01,10,11');
    assert.equal(report.verification.optimalMatchesExhaustive, true);
    assert.equal(report.slowest.rounds.length, 2);
  });

  test('flag-driven tiny case with exactly one device', () => {
    const out = runCli([
      '--addresses', '00,01',
      '--min', '1',
      '--max', '1',
      '--json',
    ]);
    const report = JSON.parse(out);
    assert.equal(report.optimalWorstCost, 1);
    assert.equal(report.tree.query, '');
    assert.equal(report.verification.legalInstanceCount, 2);
  });

  test('usage error exits non-zero without arguments', () => {
    assert.throws(() => execFileSync(node, [cli], { encoding: 'utf8' }), (error) => {
      assert.notEqual(error.status, 0);
      return /Usage:/.test(error.stderr?.toString() ?? '');
    });
  });
});
