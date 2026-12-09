#!/usr/bin/env node
/*!
 * tools/make-leaky-sample.js
 * 生成题面所述“客户下载的样例”：fixtures/customer-sample-7057.json，恰好 7057 字节。
 * 它模拟旧版客户包的错误打包方式——把带 sourcesContent 的完整 Source Map 直接放进客户下载，
 * 因此可以从中读出内部校准原文（CALIB_ORIGINAL_TEXT_MARKER 与三段/五段校准文本）。
 * 该文件是【合成证据夹具】，用于让防御性扫描有真实的阳性样本（证明检测器不是空转）。
 * 新的公开摘要 dist/public/public-summary.*.json 绝不包含这些文本。
 */
const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');
const FIXTURE = path.join(ROOT, 'fixtures', 'customer-sample-7057.json');
const TARGET_BYTES = 7057;
const FILLER_ALPHABET = '0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ-';

function readBuildASources() {
  const dir = path.join(ROOT, 'src/build-a/units');
  const names = ['calibration-core.js', 'ledger.js', 'dispatch.js', 'entry.js'];
  const sources = names.map((f) => 'src/units/' + f);
  const contents = names.map((f) => fs.readFileSync(path.join(dir, f), 'utf8'));
  sources.push('src/shared/column-probe.js', 'src/shared/lab-bootstrap.js');
  contents.push(
    fs.readFileSync(path.join(ROOT, 'src/shared/column-probe.js'), 'utf8'),
    fs.readFileSync(path.join(ROOT, 'src/shared/lab-bootstrap.js'), 'utf8')
  );
  return { sources, contents };
}

function filler(n) {
  let out = '';
  for (let i = 0; i < n; i++) out += FILLER_ALPHABET.charAt(i % FILLER_ALPHABET.length);
  return out;
}

function makeLeakySample() {
  const { sources, contents } = readBuildASources();
  const base = {
    artifact: 'customer-location-sample',
    schema: 'legacy-customer-package/0',
    synthetic: true,
    scenario: '题面合成证据：旧客户下载样例，标称 7057 字节，内嵌 sourcesContent 导致内部校准原文可读',
    channel: 'A-legacy',
    distribution: 'customer-download',
    sourceMap: {
      version: 3,
      file: 'app.buildA.legacy.js',
      sourceRoot: '',
      sources: sources,
      sourcesContent: contents,
      mappings: 'AAAA'
    },
    // 确定性填充字段：把整体字节数精确校准到题面给定的 7057
    padding: ''
  };
  const baseJson = JSON.stringify(base);
  const baseBytes = Buffer.byteLength(baseJson, 'utf8');
  const padLen = TARGET_BYTES - baseBytes;
  if (padLen < 0) {
    throw new Error('基础样例已超过 7057 字节（' + baseBytes + '），无法用填充校准');
  }
  base.padding = filler(padLen);
  const json = JSON.stringify(base);
  const bytes = Buffer.byteLength(json, 'utf8');
  if (bytes !== TARGET_BYTES) {
    throw new Error('样例字节数校准失败: ' + bytes + ' !== ' + TARGET_BYTES);
  }
  fs.mkdirSync(path.dirname(FIXTURE), { recursive: true });
  fs.writeFileSync(FIXTURE, json, 'utf8');
  return { file: FIXTURE, bytes: bytes, containsMarker: json.includes('CALIB_ORIGINAL_TEXT_MARKER_a7f3c9e2_7057') };
}

if (require.main === module) {
  try {
    const r = makeLeakySample();
    console.log('OK: 已写出 ' + path.relative(ROOT, r.file) + ' (' + r.bytes + ' 字节)；含校准标记: ' + r.containsMarker);
    if (r.bytes !== TARGET_BYTES || !r.containsMarker) process.exit(1);
  } catch (e) {
    console.error('生成泄漏样例失败:', e && e.stack ? e.stack : e);
    process.exit(1);
  }
}

module.exports = { makeLeakySample, FIXTURE, TARGET_BYTES };
