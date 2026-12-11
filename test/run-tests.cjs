#!/usr/bin/env node
'use strict';

/*
 * Node 测试入口（零依赖）：node test/run-tests.cjs
 * 执行 test/cases.js 中浏览器与 Node 共享的全部断言，并追加性能/规模验证。
 */

const fs = require('node:fs');
const path = require('node:path');
const { performance } = require('node:perf_hooks');

const Core = require(path.join(__dirname, '..', 'js', 'core.js'));
const { runAll } = require(path.join(__dirname, 'cases.js'));

const root = path.join(__dirname, '..');
const reportsPath = path.join(root, 'data', 'reports.json');

function loadFixture() {
  const text = fs.readFileSync(reportsPath, 'utf8');
  const rows = JSON.parse(text);
  if (!Array.isArray(rows)) throw new Error('data/reports.json must be a JSON array');
  return rows;
}

function runSharedCases(rows) {
  const results = runAll(Core, rows);
  let passed = 0;
  for (const result of results) {
    if (result.ok) {
      passed += 1;
      console.log('PASS  ' + result.name);
    } else {
      console.error('FAIL  ' + result.name);
      console.error('      ' + result.error);
    }
  }
  console.log('\n共享用例：' + passed + '/' + results.length + ' 通过');
  return { passed, total: results.length, allOk: passed === results.length };
}

function runArtifactFileCheck() {
  // 核验 scripts/build-public-json.cjs 生成的 dist/hit-windows.json 与核心序列化逐字节一致。
  const artifactPath = path.join(root, 'dist', 'hit-windows.json');
  if (!fs.existsSync(artifactPath)) {
    console.log('\nSKIP  dist/hit-windows.json 尚未生成（先运行 npm run build:json）');
    return true;
  }
  const onDisk = fs.readFileSync(artifactPath, 'utf8');
  const rows = loadFixture();
  const expected = Core.serializePublicJson(Core.aggregateReports(rows).totals);
  const report = Core.inspectPublicJson(onDisk);
  const ok = onDisk === expected && report.ok;
  console.log((ok ? 'PASS  ' : 'FAIL  ') + 'C20  磁盘产物 dist/hit-windows.json 与内存序列化一致且合规（' + report.bytes + ' 字节）');
  if (!ok) {
    console.error('      on-disk : ' + JSON.stringify(onDisk));
    console.error('      expected: ' + JSON.stringify(expected));
    console.error('      inspection: ' + JSON.stringify(report.forbiddenHits));
  }
  return ok;
}

function runPerformanceCheck() {
  const N = 200000;
  const big = new Array(N);
  for (let i = 0; i < N; i += 1) {
    big[i] = {
      deliveryId: 'P' + i,
      // 每 100000 个采样号出现一次重复投递，实测 Map 去重路径
      sampleId: 'PS' + (i % 100000),
      release: i % 2 === 0 ? 'A' : 'B',
      windowId: 'PW' + (i % 50000),
      reportedAt: '2026-12-11T00:00:00Z',
      calls: {
        rawK: i % 3 === 0 ? (i % 7) + 1 : 0,
        rawL: i % 4 === 0 ? 1 : 0,
        rawM: i % 5 === 0 ? 2 : 0,
      },
    };
  }

  // 预热一次（JIT / TextEncoder），再计时
  Core.aggregateReports(big.slice(0, 1000));

  const started = performance.now();
  const result = Core.aggregateReports(big);
  const elapsedMs = performance.now() - started;
  const json = Core.serializePublicJson(result.totals);
  const bytes = Core.utf8ByteLength(json);
  const budgetOk = bytes <= 160;
  const timeOk = elapsedMs < 2000;

  console.log(
    '\n性能  ' + N + ' 份投递 -> ' + result.uniqueSamples + ' 个去重采样号，' +
    '聚合耗时 ' + elapsedMs.toFixed(1) + ' ms（预算 <2000 ms）；公开 JSON ' + bytes + ' 字节（预算 160）'
  );
  console.log('      大规模输出: ' + json);
  const mem = process.memoryUsage();
  console.log('      内存 rss=' + (mem.rss / 1024 / 1024).toFixed(1) + 'MB heapUsed=' + (mem.heapUsed / 1024 / 1024).toFixed(1) + 'MB');

  if (!timeOk) {
    console.error('FAIL  性能超出 2000 ms 预算');
    return false;
  }
  if (!budgetOk) {
    console.error('FAIL  大规模结果 JSON 超出 160 字节');
    return false;
  }
  console.log('PASS  性能与输出体积边界');
  return true;
}

function main() {
  const rows = loadFixture();
  console.log('== 合成输入 data/reports.json：' + rows.length + ' 份投递 ==\n');

  const shared = runSharedCases(rows);
  const artifactOk = runArtifactFileCheck();
  const perfOk = runPerformanceCheck();

  const success = shared.allOk && artifactOk && perfOk;
  console.log('\n' + (success ? '全部核验通过 ✅' : '存在失败项 ❌'));
  process.exit(success ? 0 : 1);
}

main();
