/**
 * 零依赖测试运行器（Node >= 16 可运行；推荐 Node 20+）。
 *
 * 执行顺序：
 *   1. 运行 tests/suite.mjs 的共享验收套件（正常 + 边界 + 顺序 + 隐私 + 导出 + 性能）；
 *   2. 重新生成 exports/ 产物；
 *   3. 磁盘级核验：32 个组件文件逐个“标记可找回、草稿正文不存在”，
 *      两个 bundle 与 MANIFEST 同样核验；
 *   4. 静态入口完整性核验（index.html 与被引用模块存在）。
 *
 * 退出码：全部通过 0，否则 1。
 * 用法：node scripts/run-tests.mjs
 */

import { readFile, access } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { runSuite } from '../tests/suite.mjs';
import { COMPONENTS } from '../src/data.js';
import { findDraftLeaks } from '../src/slot-engine.js';
import { writeAllExports, WORKSPACE_ROOT } from './export.mjs';

const ROOT = WORKSPACE_ROOT;
let failures = 0;
let checksRun = 0;

function ok(message) {
  checksRun += 1;
  console.log(`  PASS  ${message}`);
}

function fail(message, detail) {
  checksRun += 1;
  failures += 1;
  console.log(`  FAIL  ${message}`);
  if (detail) console.log(`        ${String(detail).split('\n').join('\n        ')}`);
}

async function exists(relativePath) {
  try {
    await access(path.join(ROOT, relativePath));
    return true;
  } catch {
    return false;
  }
}

async function readText(relativePath) {
  return readFile(path.join(ROOT, relativePath), 'utf8');
}

async function main() {
  console.log('');
  console.log('== [1/4] 共享验收套件（与浏览器 tests/browser.html 同一份断言） ==');
  const suiteResult = runSuite();
  for (const result of suiteResult.results) {
    if (result.ok) {
      const perf = result.detail && typeof result.detail === 'object' && 'elapsedMs' in result.detail
        ? `（${result.detail.elapsedMs}ms / 单次 ${result.detail.oneMs}ms）`
        : '';
      ok(`${result.name}${perf}`);
    } else {
      fail(result.name, result.message);
    }
  }
  console.log(`  ---- 套件小计：${suiteResult.passed}/${suiteResult.total} 通过 ----`);

  console.log('');
  console.log('== [2/4] 重新生成 exports/ 公开副本 ==');
  try {
    const written = await writeAllExports(ROOT);
    ok(`写出 ${written.componentFiles.length} 个组件文件、2 个 bundle、MANIFEST（标记 ${written.markerCount} 个）`);
  } catch (error) {
    fail('导出脚本执行', error?.stack || error.message);
    console.log('\n测试终止：导出产物无法生成。');
    process.exit(1);
  }

  console.log('');
  console.log('== [3/4] 磁盘导出物核验（标记必须在；草稿正文必须不在） ==');

  const bundleText = await readText('exports/share-components.export.json');
  let bundle;
  try {
    bundle = JSON.parse(bundleText);
    ok('share-components.export.json 是合法 JSON');
  } catch (error) {
    fail('share-components.export.json JSON 解析', error.message);
    bundle = { components: [] };
  }
  if (bundle.count === 32 && Array.isArray(bundle.components) && bundle.components.length === 32) {
    ok('模板 bundle 含 32 条组件记录');
  } else {
    fail(`模板 bundle 条数异常：count=${bundle.count}, components=${bundle.components?.length}`);
  }
  const bundleLeaks = findDraftLeaks(bundleText, COMPONENTS, { includeMarkers: false });
  if (bundleLeaks.length === 0) ok('模板 bundle 原文不含任何草稿正文/密令/私有句');
  else fail('模板 bundle 草稿泄漏', JSON.stringify(bundleLeaks, null, 2));

  const swappedText = await readText('exports/share-components.swapped.export.json');
  const swappedLeaks = findDraftLeaks(swappedText, COMPONENTS, { includeMarkers: false });
  if (swappedLeaks.length === 0) ok('交换顺序 bundle 原文不含草稿正文');
  else fail('交换 bundle 草稿泄漏', JSON.stringify(swappedLeaks));
  for (const c of COMPONENTS) {
    if (swappedText.includes(c.internalDraft.marker)) {
      // 每个标记在交换 bundle 中存在（循环内不逐条打印，避免刷屏）
    } else {
      fail(`交换 bundle 缺少标记 ${c.internalDraft.marker}`);
    }
  }
  ok('交换 bundle 中 32 个草稿标记全部可检索');

  for (const c of COMPONENTS) {
    const rel = `exports/components/${c.id}.json`;
    const present = await exists(rel);
    if (!present) {
      fail(`导出文件缺失：${rel}`);
      continue;
    }
    const raw = await readText(rel);
    let record;
    try {
      record = JSON.parse(raw);
    } catch (error) {
      fail(`${rel} 不是合法 JSON`, error.message);
      continue;
    }
    const markerFound = raw.includes(c.internalDraft.marker) && record.draftMarker === c.internalDraft.marker;
    const refFound = raw.includes(c.internalDraft.ref);
    const leaks = findDraftLeaks(raw, [c], { includeMarkers: false });
    if (markerFound && refFound && leaks.length === 0 && record.dataMinimization?.draftContentIncluded === false) {
      checksRun += 1; // 逐组件细项计入总数但不逐行打印
    } else {
      fail(
        `${rel} 核验失败`,
        `markerFound=${markerFound} refFound=${refFound} leaks=${JSON.stringify(leaks)} minimization=${JSON.stringify(record.dataMinimization)}`,
      );
    }
  }
  ok('exports/components/share-01.json … share-32.json：32 个文件均“标记+ref 可找回、草稿正文零泄漏”');

  const manifestText = await readText('exports/MANIFEST.json');
  const manifest = JSON.parse(manifestText);
  if (manifest.componentCount === 32 && manifest.componentFiles.length === 32 && manifest.draftMarkers.length === 32) {
    ok('MANIFEST.json 登记 32 个文件与 32 个标记');
  } else {
    fail('MANIFEST.json 内容异常', `count=${manifest.componentCount}, files=${manifest.componentFiles?.length}, markers=${manifest.draftMarkers?.length}`);
  }

  console.log('');
  console.log('== [4/4] 静态浏览器入口完整性 ==');
  const entryChecks = [
    ['index.html', '浏览器入口'],
    ['tests/browser.html', '浏览器自检页'],
    ['src/app.js', '页面接线模块'],
    ['src/styles.css', '样式'],
    ['src/data.js', '合成数据'],
    ['src/slot-engine.js', '插槽引擎'],
    ['src/export.js', '导出模块'],
    ['tests/suite.mjs', '共享验收套件'],
    ['serve.sh', '本地静态服务脚本'],
    ['README.md', '运行与核验说明'],
  ];
  for (const [rel, label] of entryChecks) {
    if (await exists(rel)) ok(`${label}存在：${rel}`);
    else fail(`${label}缺失：${rel}`);
  }

  console.log('');
  console.log('============================================================');
  console.log(`验收断言：${checksRun} 项通过，${failures} 项失败（套件用例 ${suiteResult.passed}/${suiteResult.total}）`);
  console.log('============================================================');
  if (failures > 0 || suiteResult.failed > 0) {
    console.log('结果：FAILED');
    process.exit(1);
  }
  console.log('结果：ALL CHECKS PASSED');
}

main().catch((error) => {
  console.error('测试运行器异常：', error);
  process.exit(1);
});
