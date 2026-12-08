// Node 测试入口：npm test / node tests/run-tests.mjs
// 先确保合成样例由确定性生成器刷新（与随仓 JSON 同源），再运行与浏览器共用的核心用例，
// 最后追加仅 Node 可做的静态防御检查（本地-only、无外部地址、产物齐备）。

import { readFile, readdirSync, statSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHarness } from './harness.js';
import { registerCoreTests } from './core-cases.js';
import { buildAll } from '../scripts/build-fixtures.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, '..');
const DATA_DIR = join(ROOT, 'data');

async function loadJson(relPath) {
  const full = join(DATA_DIR, relPath);
  const text = await readFile(full, 'utf8');
  return JSON.parse(text);
}

function readTextSync(relPath) {
  return readFile(join(ROOT, relPath), 'utf8');
}

function walkJs(dir) {
  const out = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) out.push(...walkJs(full));
    else if (entry.name.endsWith('.js') || entry.name.endsWith('.mjs') || entry.name.endsWith('.html')) {
      out.push(full);
    }
  }
  return out;
}

async function runNodeOnlyChecks(h) {
  const { test, ok, eq } = h;

  await test('静态防御：src 与入口中不存在任何外部 http(s) 地址或外发 API', async () => {
    const files = [
      ...walkJs(join(ROOT, 'src')),
      join(ROOT, 'index.html'),
    ];
    const offenders = [];
    for (const file of files) {
      const text = await readFile(file, 'utf8');
      const rel = file.replace(ROOT + '/', '');
      const matches = text.match(/https?:\/\/[^\s'"`)]+/g) ?? [];
      for (const m of matches) offenders.push(`${rel}: 外部地址 ${m}`);
      if (/navigator\.sendBeacon|new WebSocket|XMLHttpRequest/.test(text)) {
        offenders.push(`${rel}: 出现外发通信 API`);
      }
    }
    eq(offenders.length, 0, `发现外部地址/外发 API：\n${offenders.join('\n')}`);
  });

  await test('静态防御：所有 fetch 目标均为相对 data/ 路径', async () => {
    const appText = await readTextSync('src/ui/app.js');
    ok(/new URL\('\.\.\/\.\.\/data\/'/.test(appText), 'app 使用相对 data 基址');
    ok(!/fetch\(\s*['"]https?:/.test(appText), '没有绝对 URL fetch');
  });

  await test('产物齐备：入口、三套诊断、四张地图、三个 bundle、README 与核验脚本', () => {
    const mustExist = [
      'index.html',
      'README.md',
      'package.json',
      'src/ui/app.js',
      'src/styles.css',
      'scripts/serve.mjs',
      'scripts/verify.mjs',
      'tests/browser-tests.html',
      'data/releases.json',
      'data/diagnostics-alternating.json',
      'data/diagnostics-threeway.json',
      'data/diagnostics-edge.json',
      'data/maps/v1/bundle.js.map',
      'data/maps/v2/bundle.js.map',
      'data/maps/v3/bundle.js.map',
      'data/maps/bad/bundle.js.map',
      'data/bundles/v1/bundle.js',
      'data/bundles/v2/bundle.js',
      'data/bundles/v3/bundle.js',
    ];
    for (const rel of mustExist) {
      let st;
      try {
        st = statSync(join(ROOT, rel));
      } catch {
        throw new Error(`缺少必需产物: ${rel}`);
      }
      ok(st.isFile() && st.size > 0, `${rel} 存在且非空`);
    }
  });

  await test('样例真实性：三张正式地图的 mappings 非空且均声明 file=bundle.js', async () => {
    for (const id of ['v1', 'v2', 'v3']) {
      const map = await loadJson(`maps/${id}/bundle.js.map`);
      eq(map.version, 3);
      eq(map.file, 'bundle.js');
      ok(typeof map.mappings === 'string' && map.mappings.length > 20, `${id} mappings 有实质内容`);
      ok(Array.isArray(map.sourcesContent) && typeof map.sourcesContent[0] === 'string' && map.sourcesContent[0].includes('checkout'), `${id} 含合成源码`);
    }
  });
}

export async function runAll() {
  // 刷新合成样例，保证测试针对“生成器 → 落盘 JSON”的同一真相
  buildAll();

  const h = createHarness();
  await registerCoreTests(h, { loadJson });
  await runNodeOnlyChecks(h);

  const report = h.textReport();
  // eslint-disable-next-line no-console
  console.log(`\n${report}\n`);
  const s = h.summary();
  return { ok: s.failed === 0, summary: s, report };
}

function main() {
  runAll()
    .then((result) => {
      process.exitCode = result.ok ? 0 : 1;
    })
    .catch((err) => {
      console.error('测试运行器自身出错：', err);
      process.exitCode = 2;
    });
}

const invoked = process.argv[1] ? fileURLToPath(import.meta.url) : '';
if (process.argv[1] && invoked === resolve(process.argv[1])) {
  main();
}
