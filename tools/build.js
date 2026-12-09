#!/usr/bin/env node
/*!
 * tools/build.js —— 零依赖确定性构建器（仅使用 Node 内置模块与 src/mapping/mapper.js）。
 *
 * 为两个合成构建通道 A/B 分别产出：
 *   dist/app.build<X>.js                         可在真实浏览器/Node 执行的生成 bundle
 *   dist/app.build<X>.js.map                     标准 Source Map v3（VLQ + sourcesContent，内部）
 *   dist/internal/location-package.build<X>.json 内部定位包（生成位置 mappings + 原始文本）
 *   dist/public/public-summary.build<X>.json     公开客户摘要（仅单元名 + 原始行列行表，<=2048B）
 *   dist/packages.json                           两个包的索引（含 buildId 指纹）
 *
 * 变换模型（列保持）：每个原始单元逐行原样拼入 bundle，仅在单元前加生成专用 banner，
 * 前置若干构建行；因此 原始 0-based 列 == 生成 0-based 列，行号由行计划精确记录。
 */
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const mapper = require('../src/mapping/mapper');

const ROOT = path.join(__dirname, '..');
const DIST = path.join(ROOT, 'dist');

const BUILD_CONFIGS = [
  {
    key: 'A',
    label: 'buildA',
    channel: 'A',
    unitDir: path.join(ROOT, 'src/build-a/units'),
    unitFiles: ['calibration-core.js', 'ledger.js', 'dispatch.js', 'entry.js'],
    sharedFiles: ['column-probe.js', 'lab-bootstrap.js']
  },
  {
    key: 'B',
    label: 'buildB',
    channel: 'B',
    unitDir: path.join(ROOT, 'src/build-b/units'),
    unitFiles: ['calibration-core.js', 'ledger.js', 'dispatch.js', 'entry.js'],
    sharedFiles: ['column-probe.js', 'lab-bootstrap.js']
  }
];

function readSourceLines(file) {
  const content = fs.readFileSync(file, 'utf8').replace(/\r\n/g, '\n');
  const lines = content.split('\n');
  // 文件以换行结尾时 split 会产生一个尾部空串，去掉它；文件内部空行保留。
  if (lines.length > 0 && lines[lines.length - 1] === '') lines.pop();
  return { content: content, lines: lines };
}

function sha256Short(text) {
  return crypto.createHash('sha256').update(text, 'utf8').digest('hex').slice(0, 10);
}

function ensureDir(dir) {
  fs.mkdirSync(dir, { recursive: true });
}

/**
 * 构建单个通道。返回产物清单与行计划。
 */
function buildChannel(cfg) {
  const sources = []; // { logicalName, content, lines }
  for (const file of cfg.unitFiles) {
    const abs = path.join(cfg.unitDir, file);
    const loaded = readSourceLines(abs);
    sources.push({ logicalName: 'src/units/' + file, abs: abs, content: loaded.content, lines: loaded.lines });
  }
  for (const file of cfg.sharedFiles) {
    const abs = path.join(ROOT, 'src/shared', file);
    const loaded = readSourceLines(abs);
    sources.push({ logicalName: 'src/shared/' + file, abs: abs, content: loaded.content, lines: loaded.lines });
  }

  // 构建指纹：对“逻辑名 + 原文”的有序序列取哈希；源码行号变化必然改变 buildId。
  const fingerprintInput = sources.map((s) => s.logicalName + '\0' + s.content).join('\0');
  const buildId = cfg.label + '-' + sha256Short(fingerprintInput);

  const outLines = [];
  const plan = []; // 与 outLines 对齐：null=生成专用行；否则 { u: 源索引, ol0: 原始 0-based 行 }

  function addGenerated(line) { outLines.push(line); plan.push(null); }
  function addSourceLine(line, u, ol0) { outLines.push(line); plan.push({ u: u, ol0: ol0 }); }

  // 前置构建行（生成专用，不映射到任何原始单元）
  addGenerated('//! LocationLab synthetic bundle — channel ' + cfg.channel + ' (' + cfg.label + ')');
  addGenerated('//! 合成输入：本地前端防御性数据最小化验证；仅 localhost，无外部依赖。');
  addGenerated('var BUILD_ID = "' + buildId + '";');
  addGenerated('var BUILD_CHANNEL = "' + cfg.channel + '";');

  sources.forEach((src, u) => {
    addGenerated('//# region ' + src.logicalName);
    src.lines.forEach((textLine, ol0) => addSourceLine(textLine, u, ol0));
  });

  const bundleText = outLines.join('\n') + '\n';
  const bundleName = 'app.' + cfg.label + '.js';

  // ---- 标准 Source Map v3：为每条原始行的每一列生成稠密段，保证列级精确 ----
  const mappingsLines = [];
  const linePlanReport = [];
  for (let gl0 = 0; gl0 < outLines.length; gl0++) {
    const p = plan[gl0];
    if (!p) { mappingsLines.push([]); continue; }
    const src = sources[p.u];
    const textLine = src.lines[p.ol0];
    const segments = [];
    for (let c = 0; c <= textLine.length; c++) {
      segments.push({ gCol: c, s: p.u, oLine: p.ol0, oCol: c });
    }
    mappingsLines.push(segments);
    linePlanReport.push({
      generatedLine1: gl0 + 1,
      unit: src.logicalName,
      originalLine1: p.ol0 + 1,
      text: textLine
    });
  }
  const mappings = mapper.encodeMappings(mappingsLines);

  const sourceMap = {
    version: 3,
    file: bundleName,
    sourceRoot: '',
    sources: sources.map((s) => s.logicalName),
    sourcesContent: sources.map((s) => s.content),
    mappings: mappings,
    // 非标准扩展字段：构建指纹与通道（内部包可读）
    buildId: buildId,
    channel: cfg.channel,
    buildLabel: cfg.label
  };

  // ---- 公开客户摘要：仅单元名称 + 原始行列行表（列保持，列由堆栈列直接换算）----
  const summaryLines = [];
  for (let gl0 = 0; gl0 < outLines.length; gl0++) {
    const p = plan[gl0];
    if (!p) continue;
    summaryLines.push([gl0 + 1, p.u, p.ol0 + 1]); // [生成行(1-based), 单元索引, 原始行(1-based)]
  }
  const publicSummary = {
    format: 'location-summary/1',
    buildId: buildId,
    channel: cfg.channel,
    bundle: bundleName,
    maxBytes: mapper.PUBLIC_SUMMARY_MAX_BYTES,
    units: sources.map((s) => s.logicalName),
    lines: summaryLines
  };
  const summaryJson = JSON.stringify(publicSummary);
  const summaryBytes = Buffer.byteLength(summaryJson, 'utf8');
  if (summaryBytes > mapper.PUBLIC_SUMMARY_MAX_BYTES) {
    throw new Error('公开摘要超过 2KiB 上限: ' + summaryBytes + ' > ' + mapper.PUBLIC_SUMMARY_MAX_BYTES);
  }

  // ---- 写产物 ----
  ensureDir(path.join(DIST));
  ensureDir(path.join(DIST, 'internal'));
  ensureDir(path.join(DIST, 'public'));

  fs.writeFileSync(path.join(DIST, bundleName), bundleText, 'utf8');
  fs.writeFileSync(path.join(DIST, bundleName + '.map'), JSON.stringify(sourceMap, null, 2), 'utf8');
  fs.writeFileSync(path.join(DIST, 'internal', 'location-package.' + cfg.label + '.json'),
    JSON.stringify(sourceMap, null, 2), 'utf8');
  fs.writeFileSync(path.join(DIST, 'internal', 'manifest.' + cfg.label + '.json'), JSON.stringify({
    package: 'internal-location-package/1',
    buildId: buildId,
    channel: cfg.channel,
    bundle: bundleName,
    map: '../' + bundleName + '.map',
    containsGeneratedMappings: true,
    containsSourcesContent: true,
    note: '内部包同时装有生成位置(mappings)与校准原文(sourcesContent)，仅限内部。'
  }, null, 2), 'utf8');
  fs.writeFileSync(path.join(DIST, 'public', 'public-summary.' + cfg.label + '.json'), summaryJson, 'utf8');
  fs.writeFileSync(path.join(DIST, 'public', 'manifest.' + cfg.label + '.json'), JSON.stringify({
    package: 'public-customer-summary/1',
    buildId: buildId,
    channel: cfg.channel,
    summary: 'public-summary.' + cfg.label + '.json',
    maxBytes: mapper.PUBLIC_SUMMARY_MAX_BYTES,
    containsSourceText: false,
    dataInventory: ['unit name', 'generated line key', 'original line', 'original column(derived)']
  }, null, 2), 'utf8');
  fs.writeFileSync(path.join(DIST, 'build-report.' + cfg.label + '.json'), JSON.stringify({
    buildId: buildId, channel: cfg.channel, bundle: bundleName,
    bundleBytes: Buffer.byteLength(bundleText, 'utf8'),
    mapBytes: Buffer.byteLength(JSON.stringify(sourceMap), 'utf8'),
    summaryBytes: summaryBytes,
    sourceCount: sources.length,
    mappedLineCount: summaryLines.length,
    linePlan: linePlanReport
  }, null, 2), 'utf8');

  return {
    cfg: cfg, buildId: buildId, bundleName: bundleName,
    bundleText: bundleText, sourceMap: sourceMap, publicSummary: publicSummary,
    summaryBytes: summaryBytes, plan: plan, outLines: outLines, sources: sources,
    linePlanReport: linePlanReport
  };
}

function buildAll() {
  const results = BUILD_CONFIGS.map(buildChannel);
  const index = {
    format: 'location-packages-index/1',
    generatedAt: 'synthetic-deterministic-build',
    packages: {}
  };
  for (const r of results) {
    index.packages[r.cfg.key] = {
      channel: r.cfg.channel,
      buildId: r.buildId,
      bundle: r.bundleName,
      bundleUrl: '/dist/' + r.bundleName,
      internalPackage: '/dist/internal/location-package.' + r.cfg.label + '.json',
      publicSummary: '/dist/public/public-summary.' + r.cfg.label + '.json',
      summaryBytes: r.summaryBytes,
      summaryLimitBytes: mapper.PUBLIC_SUMMARY_MAX_BYTES
    };
  }
  fs.writeFileSync(path.join(DIST, 'packages.json'), JSON.stringify(index, null, 2), 'utf8');
  return { results: results, index: index };
}

function printReport(built) {
  console.log('=== 构建完成（合成，零依赖）===');
  for (const r of built.results) {
    console.log('[' + r.cfg.channel + '] ' + r.cfg.label + ' buildId=' + r.buildId);
    console.log('    bundle  : dist/' + r.bundleName + ' (' + Buffer.byteLength(r.bundleText) + ' B)');
    console.log('    internal: dist/internal/location-package.' + r.cfg.label + '.json (含 sourcesContent 校准原文)');
    console.log('    public  : dist/public/public-summary.' + r.cfg.label + '.json (' + r.summaryBytes + '/' + mapper.PUBLIC_SUMMARY_MAX_BYTES + ' B)');
    // 打印关键锚点行，便于人工核对真实堆栈
    const anchors = r.linePlanReport.filter((e) =>
      e.unit.endsWith('calibration-core.js') && /OUT_OF_RANGE|super\(message\)|function calibrateCoordinate|function roundCoordinate/.test(e.text) ||
      e.unit.endsWith('column-probe.js') ||
      e.unit.endsWith('entry.js') && /runLocationDemo\(seed\)|dispatchRequest\(request\)/.test(e.text));
    for (const a of anchors) {
      console.log('    anchor  ' + a.generatedLine1 + ' -> ' + a.unit + ':' + a.originalLine1 + '  | ' + a.text.trim().slice(0, 64));
    }
  }
  const [a, b] = built.results;
  if (a.buildId === b.buildId) throw new Error('两个构建的 buildId 不应相同');
  console.log('buildId 隔离: A=' + a.buildId + '  B=' + b.buildId);
}

if (require.main === module) {
  try {
    const built = buildAll();
    printReport(built);
    console.log('OK: 构建产物已写入 dist/');
  } catch (e) {
    console.error('构建失败:', e && e.stack ? e.stack : e);
    process.exit(1);
  }
}

module.exports = { buildAll, buildChannel, BUILD_CONFIGS, ROOT, DIST };
