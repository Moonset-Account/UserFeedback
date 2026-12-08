/**
 * 导出脚本：把 32 个合成组件的公开副本写入 exports/。
 *
 * 产物：
 *   exports/share-components.export.json         模板顺序的 32 组件 bundle
 *   exports/share-components.swapped.export.json 交换插槽顺序后的 bundle（同样验收）
 *   exports/components/share-01.json ... 32     每个组件一条公开导出记录（含 draftMarker）
 *   exports/MANIFEST.json                        文件清单与标记索引
 *
 * 用法：node scripts/export.mjs
 * 也可被测试运行器以 writeAllExports() 复用。
 */

import { mkdir, writeFile, readdir, unlink } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { COMPONENTS } from '../src/data.js';
import { buildExportBundle, serializeBundle } from '../src/export.js';

const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url));
export const WORKSPACE_ROOT = path.resolve(SCRIPT_DIR, '..');

/**
 * 生成全部导出产物。
 * @param {string} [targetRoot]
 * @returns {Promise<{outDir:string, componentFiles:string[], markerCount:number}>}
 */
export async function writeAllExports(targetRoot = WORKSPACE_ROOT) {
  const outDir = path.join(targetRoot, 'exports');
  const componentDir = path.join(outDir, 'components');
  await mkdir(componentDir, { recursive: true });

  const templateBundle = buildExportBundle(COMPONENTS, 'template');
  const swappedBundle = buildExportBundle(COMPONENTS, 'swapped');

  await writeFile(path.join(outDir, 'share-components.export.json'), serializeBundle(templateBundle), 'utf8');
  await writeFile(path.join(outDir, 'share-components.swapped.export.json'), serializeBundle(swappedBundle), 'utf8');

  const componentFiles = [];
  for (const record of templateBundle.components) {
    const file = path.join(componentDir, `${record.id}.json`);
    await writeFile(file, `${JSON.stringify(record, null, 2)}\n`, 'utf8');
    componentFiles.push(path.relative(targetRoot, file));
  }

  const manifest = {
    format: 'share-component-export-manifest/v1',
    componentCount: templateBundle.count,
    layouts: {
      template: 'share-components.export.json',
      swapped: 'share-components.swapped.export.json',
    },
    componentDirectory: 'exports/components',
    componentFiles,
    draftMarkers: templateBundle.draftMarkers,
    privacy: {
      draftProseIncluded: false,
      markerIncludedInEveryComponent: true,
    },
  };
  await writeFile(path.join(outDir, 'MANIFEST.json'), `${JSON.stringify(manifest, null, 2)}\n`, 'utf8');

  // 清理可能残留的旧 share-*.json（例如数据集规模变化时），保持目录与 32 一致。
  const expectedNames = new Set(componentFiles.map((file) => path.basename(file)));
  const existing = await readdir(componentDir);
  for (const name of existing) {
    if (name.startsWith('share-') && name.endsWith('.json') && !expectedNames.has(name)) {
      await unlink(path.join(componentDir, name));
    }
  }

  return { outDir, componentFiles, markerCount: templateBundle.draftMarkers.length };
}

const invokedPath = process.argv[1] ? path.resolve(process.argv[1]) : null;
const isMain = invokedPath === fileURLToPath(import.meta.url);

if (isMain) {
  writeAllExports()
    .then((result) => {
      console.log(`[export] 已写入 ${result.componentFiles.length} 个组件文件 + 2 个 bundle + MANIFEST`);
      console.log(`[export] 输出目录：${result.outDir}`);
      console.log(`[export] 草稿标记数：${result.markerCount}（每个导出组件均可找回）`);
    })
    .catch((error) => {
      console.error('[export] 失败：', error);
      process.exitCode = 1;
    });
}
