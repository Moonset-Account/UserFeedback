// 测试公共辅助：读取随题合成数据、构建 fs 加载器、在 vm 中真实执行 bundle。
import { readFile } from 'node:fs/promises';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';
import { parseSourceMap } from '../src/core/sourcemap.js';

export const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
export const DATA_DIR = join(ROOT, 'data');

export function dataPath(name) {
  return join(DATA_DIR, name);
}

export async function readDataText(name) {
  return readFile(dataPath(name), 'utf8');
}

export function readDataTextSync(name) {
  return readFileSync(dataPath(name), 'utf8');
}

/** 解析仓库中提交的真实 data/bundle.js.map（不是内存计划对象）。 */
export async function loadShippedSourceMap() {
  const json = await readDataText('bundle.js.map');
  return parseSourceMap(JSON.parse(json));
}

/** 给 SourceStore 用的 fs 加载器：source 是 sources 数组里的相对路径。 */
export function fsSourceLoader() {
  return async (source) => readDataText(source);
}

/**
 * 在 Node vm 中执行仓库里的 data/bundle.js（单行发布包），
 * 通过 bundle 内置的 __FEEDBACK_COLLECT__ 钩子收集真实 V8 堆栈。
 * 返回 [{name, stack}]，顺序与 bundle 内场景执行顺序一致。
 */
export function runShippedBundleInVm() {
  const code = readDataTextSync('bundle.js');
  /** @type {Array<{name:string, stack:string}>} */
  const collected = [];
  const sandbox = {
    __FEEDBACK_COLLECT__(name, stack) {
      collected.push({ name: String(name), stack: String(stack) });
    },
    console,
  };
  vm.runInNewContext(code, sandbox, { filename: 'bundle.js' });
  return collected;
}

/** 内存加载器：直接使用计划中的单元正文（不碰磁盘），并记录调用。 */
export function planSourceLoader(plan) {
  const calls = [];
  const texts = { 'jia.js': plan.units.jia.source, 'yi.js': plan.units.yi.source };
  return {
    calls,
    async load(source) {
      calls.push(source);
      if (!(source in texts)) throw new Error(`未知合成来源: ${source}`);
      return texts[source];
    },
  };
}
