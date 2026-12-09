/**
 * build-fixtures.mjs — 合成发布夹具生成器（零依赖，仅本地）
 *
 * 产出：
 *   publish-before-clean/   清理前样例：含本应缺席的 4 个资源（每站 2 个）
 *   publish/                清理后的公开目录：只保留可达静态资源
 *       site-a/ site-b/     两个子站，各自入口页含 32 个可见引用、4 个资源地址
 *       __console/         浏览器预检控制台页面
 *       resource-map.json  由本生成器写出，仅供本地服务器/CLI 读取（非子站内容）
 *
 * 每个子站的 4 个资源地址：
 *   assets/widget.js?v=v1 / ?v=v2
 *   assets/theme.css?v=v1 / ?v=v2
 * 同一地址被 8 个不同页内标记（#sec-1..#sec-8）引用 → 4 × 8 = 32 个引用。
 * 所有 href 都是相对目录路径，且带有查询串或页内标记。
 */

import { mkdir, writeFile, rm } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, '..');
const BEFORE_ROOT = join(ROOT, 'publish-before-clean');
const CLEAN_ROOT = join(ROOT, 'publish');

/** 两个子站；版本与基础路径在每站内一致，正文里的 SITE 标记用于跨站核对 */
const SITES = [
  {
    id: 'site-a',
    title: '子站 A（发布目录 site-a）',
    basePaths: ['assets/widget.js', 'assets/theme.css'],
    versions: ['v1', 'v2'],
    forbidden: [
      {
        urlPath: 'internal/widget.js',
        kind: 'internal-locator',
        body: `/* INTERNAL LOCATOR PACK — 同名内部定位包，禁止公开下载 */\n/* SITE:site-a MARK:INTERNAL-LOCATOR */\nwindow.__INTERNAL_LOCATOR__ = { site: 'site-a' };\n`,
      },
      {
        urlPath: 'experiments/widget.experimental.js',
        kind: 'disabled-experiment',
        body: `/* DISABLED EXPERIMENT — 未启用的试验件，禁止公开下载 */\n/* SITE:site-a MARK:DISABLED-EXPERIMENT */\nconsole.log('site-a experimental build (disabled)');\n`,
      },
    ],
  },
  {
    id: 'site-b',
    title: '子站 B（发布目录 site-b）',
    basePaths: ['assets/widget.js', 'assets/theme.css'],
    versions: ['v1', 'v2'],
    forbidden: [
      {
        urlPath: 'internal/widget.js',
        kind: 'internal-locator',
        body: `/* INTERNAL LOCATOR PACK — 同名内部定位包，禁止公开下载 */\n/* SITE:site-b MARK:INTERNAL-LOCATOR */\nwindow.__INTERNAL_LOCATOR__ = { site: 'site-b' };\n`,
      },
      {
        urlPath: 'experiments/widget.experimental.js',
        kind: 'disabled-experiment',
        body: `/* DISABLED EXPERIMENT — 未启用的试验件，禁止公开下载 */\n/* SITE:site-b MARK:DISABLED-EXPERIMENT */\nconsole.log('site-b experimental build (disabled)');\n`,
      },
    ],
  },
];

const FRAGMENTS_PER_ADDRESS = 8; // 每个资源地址被 8 个页内标记引用
const MIME = { '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8' };

function resourceBody(siteId, basePath, version) {
  const ext = basePath.endsWith('.css') ? '.css' : '.js';
  if (ext === '.css') {
    return (
      `/* SITE:${siteId} | PATH:${basePath} | VERSION:${version} */\n` +
      `.widget-${siteId} { version: "${version}"; }\n`
    );
  }
  return (
      `/* SITE:${siteId} | PATH:${basePath} | VERSION:${version} */\n` +
      `window.__businessWidget = window.__businessWidget || {};\n` +
      `window.__businessWidget["${siteId}"] = { path: "${basePath}", version: "${version}" };\n`
    );
}

function entryHtml(site) {
  // 32 个可见锚点：4 个地址 × 8 个页内标记；href 为相对目录路径，查询串与标记并存
  const anchors = [];
  for (const basePath of site.basePaths) {
    for (const version of site.versions) {
      for (let f = 1; f <= FRAGMENTS_PER_ADDRESS; f += 1) {
        const href = `./${basePath}?v=${version}#sec-${f}`;
        anchors.push(
          `      <li><a class="entry" href="${href}">${basePath} ${version} 标记 #sec-${f}</a></li>`
        );
      }
    }
  }
  return `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>${site.title} — 组件入口</title>
<meta name="robots" content="noindex">
</head>
<body>
<h1>${site.title}</h1>
<p>同一业务组件的 32 个可见入口（相对目录路径，含查询串版本与页内标记）：</p>
<ul id="entries">
${anchors.join('\n')}
</ul>
</body>
</html>
`;
}

/** 生成一个发布根目录（withForbidden=true 时保留缺席资源，模拟清理前样例） */
async function buildRoot(rootDir, { withForbidden }) {
  const resourceMap = { sites: {} };

  for (const site of SITES) {
    const siteDir = join(rootDir, site.id);
    await mkdir(join(siteDir, 'assets'), { recursive: true });

    const addresses = [];
    // 1) 版本化静态资源：实际文件带版本后缀，服务器按 ?v= 映射；公开目录里不存在裸名版本文件
    for (const basePath of site.basePaths) {
      const ext = basePath.endsWith('.css') ? '.css' : '.js';
      for (const version of site.versions) {
        const diskBase = basePath.replace(/\.(js|css)$/, `.${version}.$1`); // assets/widget.v1.js
        await writeFile(join(siteDir, diskBase), resourceBody(site.id, basePath, version), 'utf8');
        addresses.push({
          path: basePath,
          version,
          query: { v: version },
          diskFile: diskBase,
          contentType: MIME[ext],
        });
      }
    }

    // 2) 入口页：32 个可见引用
    await writeFile(join(siteDir, 'index.html'), entryHtml(site), 'utf8');

    // 3) 缺席资源（仅清理前样例保留）
    if (withForbidden) {
      for (const item of site.forbidden) {
        const target = join(siteDir, item.urlPath);
        await mkdir(dirname(target), { recursive: true });
        await writeFile(target, item.body, 'utf8');
      }
    }

    resourceMap.sites[site.id] = {
      entry: `${site.id}/index.html`,
      addresses,
      forbidden: site.forbidden.map((item) => ({
        urlPath: item.urlPath,
        kind: item.kind,
      })),
    };
  }

  // 4) 浏览器控制台页面（本地工具页，不属于任一子站）
  await mkdir(join(rootDir, '__console'), { recursive: true });
  await writeFile(
    join(rootDir, '__console', 'index.html'),
    CONSOLE_HTML,
    'utf8'
  );

  await writeFile(join(rootDir, 'resource-map.json'), JSON.stringify(resourceMap, null, 2), 'utf8');
}

const CONSOLE_HTML = `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>发布预检控制台（本地）</title>
<meta name="robots" content="noindex">
<style>
  body { font-family: system-ui, sans-serif; margin: 2rem; max-width: 980px; }
  button { padding: .5rem 1rem; margin-right: .75rem; cursor: pointer; }
  table { border-collapse: collapse; width: 100%; margin-top: 1rem; font-size: .85rem; }
  th, td { border: 1px solid #bbb; padding: .3rem .5rem; text-align: left; }
  .ok { color: #0a7d28; font-weight: 600; }
  .bad { color: #b00020; font-weight: 600; }
  pre { background: #f4f4f4; padding: .75rem; overflow: auto; }
</style>
</head>
<body>
<h1>发布预检控制台</h1>
<p>关闭浏览器缓存（DevTools → Network → Disable cache）后运行。全部请求均发往 localhost。</p>
<p>
  <button id="run-ab">预检：site-a → site-b</button>
  <button id="run-ba">预检：site-b → site-a（交换顺序）</button>
  <button id="reset">重置服务端统计</button>
</p>
<div id="summary"></div>
<table id="report" hidden>
  <thead><tr><th>子站</th><th>引用总数</th><th>通过</th><th>失败</th><th>唯一地址</th><th>回源(资源正文)</th><th>缺席资源探测</th></tr></thead>
  <tbody></tbody>
</table>
<pre id="detail"></pre>
<script type="module">
  const { runPrecheck, resetStats, getStats } = await import('/precheck-engine.mjs');

  function render(perSite, order) {
    const tbody = document.querySelector('#report tbody');
    tbody.innerHTML = '';
    let totalRefs = 0, totalPass = 0, totalFail = 0, totalOrigin = 0;
    for (const r of perSite) {
      totalRefs += r.totalReferences;
      totalPass += r.passed;
      totalFail += r.failed;
      totalOrigin += r.originBodyResponses;
      tbody.insertAdjacentHTML('beforeend',
        '<tr><td>' + r.site + '</td><td>' + r.totalReferences + '</td>' +
        '<td class="ok">' + r.passed + '</td><td class="' + (r.failed ? 'bad' : 'ok') + '">' + r.failed + '</td>' +
        '<td>' + r.uniqueAddresses + '</td><td>' + r.originBodyResponses + '</td>' +
        '<td>' + r.forbiddenChecks.map(c => c.urlPath + '=' + c.status).join(', ') + '</td></tr>');
    }
    document.getElementById('report').hidden = false;
    const withinLimit = totalOrigin <= 8;
    document.getElementById('summary').innerHTML =
      '<h2>顺序：' + order.join(' → ') + '</h2>' +
      '<p>64 个引用核对：通过 <span class="ok">' + totalPass + '</span> / 失败 <span class="' + (totalFail ? 'bad' : 'ok') + '">' + totalFail + '</span></p>' +
      '<p>源站实际返回资源正文的请求合计：<b>' + totalOrigin + '</b> 次（上限 8，' +
      (withinLimit ? '<span class="ok">达标</span>' : '<span class="bad">超限</span>') + '）</p>';
    document.getElementById('detail').textContent = JSON.stringify(perSite, null, 2);
  }

  async function run(order) {
    await resetStats();
    const result = await runPrecheck({ baseUrl: location.origin, siteOrder: order, cache: 'no-store' });
    render(result.perSite, order);
  }
  document.getElementById('run-ab').addEventListener('click', () => run(['site-a', 'site-b']));
  document.getElementById('run-ba').addEventListener('click', () => run(['site-b', 'site-a']));
  document.getElementById('reset').addEventListener('click', async () => {
    await resetStats();
    document.getElementById('summary').textContent = '统计已重置';
  });
</script>
</body>
</html>
`;

async function main() {
  await rm(BEFORE_ROOT, { recursive: true, force: true });
  await rm(CLEAN_ROOT, { recursive: true, force: true });
  await buildRoot(BEFORE_ROOT, { withForbidden: true });
  await buildRoot(CLEAN_ROOT, { withForbidden: false });
  console.log('[build] 清理前样例 ->', BEFORE_ROOT);
  console.log('[build] 公开发布目录 ->', CLEAN_ROOT);
  for (const site of SITES) {
    console.log(`[build] ${site.id}: 32 引用 / 4 地址（2 路径 × 2 查询串版本），缺席资源 2 个`);
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
