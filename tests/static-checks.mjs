// Static, dependency-free checks for the medium-split specimen page.
// Covers: file layout, per-medium byte budgets (with boundary predicate
// unit cases), exact colour/letter-spacing tokens, marker counts in the
// 24..37 range (24 / 30 / 37), first-paint inline critical rules, the
// medium-only loader architecture, and localhost-only references.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
export const ROOT = path.resolve(HERE, '..');

export const BUDGET = { screen: 600, print: 1000 };
export const TOKEN = {
  screen: { rgb: 'rgb(30,70,90)', spaced: 'rgb(30, 70, 90)', spacing: 'letter-spacing:1px', px: '1px', channels: [30, 70, 90] },
  print: { rgb: 'rgb(12,24,36)', spaced: 'rgb(12, 24, 36)', spacing: 'letter-spacing:2px', px: '2px', channels: [12, 24, 36] },
};

export const PAGES = [
  { rel: 'index.html', count: 30, cssBase: 'css' },
  { rel: 'examples/segments-24.html', count: 24, cssBase: '../css' },
  { rel: 'examples/segments-37.html', count: 37, cssBase: '../css' },
];

export function checkBudget(byteLength, limit) {
  return { ok: byteLength <= limit, byteLength, limit, headroom: limit - byteLength };
}

function read(rel) {
  return fs.readFileSync(path.join(ROOT, rel), 'utf8');
}

function byteLength(rel) {
  return Buffer.byteLength(read(rel), 'utf8');
}

export function runStaticChecks() {
  const results = [];
  const add = (name, ok, detail = '') => {
    results.push({ suite: 'static', name, status: ok ? 'pass' : 'fail', detail: String(detail) });
  };

  // ---- 1. Required entry / asset layout ---------------------------------
  const required = [
    'index.html',
    'server.js',
    'package.json',
    'README.md',
    'css/screen.css',
    'css/print.css',
    'examples/segments-24.html',
    'examples/segments-37.html',
    'tests/cdp.mjs',
    'tests/browser-check.mjs',
    'tests/run-all.mjs',
  ];
  for (const rel of required) {
    let exists = false;
    try { exists = fs.statSync(path.join(ROOT, rel)).isFile(); } catch { exists = false; }
    add('必备文件存在：' + rel, exists, exists ? '' : '缺失');
  }

  // ---- 2. Byte budgets for the two style bodies -------------------------
  const screenBytes = byteLength('css/screen.css');
  const printBytes = byteLength('css/print.css');
  const screenBudget = checkBudget(screenBytes, BUDGET.screen);
  const printBudget = checkBudget(printBytes, BUDGET.print);
  add(
    '屏幕样式正文 <= 600 字节',
    screenBudget.ok,
    screenBytes + ' 字节 / 上限 ' + BUDGET.screen + '（余量 ' + screenBudget.headroom + '）'
  );
  add(
    '打印样式正文 <= 1000 字节',
    printBudget.ok,
    printBytes + ' 字节 / 上限 ' + BUDGET.print + '（余量 ' + printBudget.headroom + '）'
  );

  // Boundary-condition unit checks for the budget predicate itself, using
  // synthetic inputs (equality must pass; one byte over must fail).
  add('预算边界谓词：600 == 600 通过', checkBudget(600, 600).ok);
  add('预算边界谓词：601 > 600 拒绝', !checkBudget(601, 600).ok);
  add('预算边界谓词：1000 == 1000 通过', checkBudget(1000, 1000).ok);
  add('预算边界谓词：1001 > 1000 拒绝', !checkBudget(1001, 1000).ok);

  // The two packages are genuinely separate bodies (not one combined file).
  add('两份样式正文为独立文件且内容不同', screenBytes !== printBytes && read('css/screen.css') !== read('css/print.css'));

  // ---- 3. Exact medium tokens inside the style bodies -------------------
  const screenCss = read('css/screen.css');
  const printCss = read('css/print.css');
  add('screen.css 含屏幕颜色 rgb(30,70,90)', screenCss.includes(TOKEN.screen.rgb));
  add('screen.css 含屏幕字距 letter-spacing:1px', screenCss.includes(TOKEN.screen.spacing));
  add('print.css 含打印颜色 rgb(12,24,36)', printCss.includes(TOKEN.print.rgb));
  add('print.css 含打印字距 letter-spacing:2px', printCss.includes(TOKEN.print.spacing));
  add('screen.css 的 .segment 规则承载屏幕令牌', /\.segment[^{}]*\{[^{}]*color:rgb\(30,70,90\)[^{}]*letter-spacing:1px/.test(screenCss));
  add('print.css 的 .segment 规则承载打印令牌', /\.segment\{[^{}]*color:rgb\(12,24,36\)[^{}]*letter-spacing:2px/.test(printCss));

  // ---- 4. Pages: marker counts, range, sequence, critical first paint ---
  for (const page of PAGES) {
    const html = read(page.rel);
    const values = [...html.matchAll(/data-segment="(\d+)"/g)].map((m) => Number(m[1]));
    const countOk = values.length === page.count;
    const inRange = values.length >= 24 && values.length <= 37;
    const sequential = values.length === page.count && values.every((v, i) => v === i + 1);
    add(page.rel + ' 段标数量 == ' + page.count, countOk, '实际 ' + values.length);
    add(page.rel + ' 段标数量落在 24..37 区间', inRange, 'count=' + values.length);
    add(page.rel + ' data-segment 编号 1..N 连续无缺', sequential);

    // Each marker carries the canonical hook classes.
    const classHits = (html.match(/class="segment segment-label segment-marker duanbiao"/g) || []).length;
    add(page.rel + ' 每个段标带多选择器钩子类', classHits === page.count, '命中 ' + classHits + '/' + page.count);

    // Inline critical rules for BOTH media must be present in <head> and must
    // contain the exact token adjacency so first paint is correct.
    add(
      page.rel + ' 内联屏幕首帧关键令牌',
      html.includes('@media screen{') && html.includes('color:rgb(30,70,90);letter-spacing:1px')
    );
    add(
      page.rel + ' 内联打印首帧关键令牌',
      html.includes('@media print{') && html.includes('color:rgb(12,24,36);letter-spacing:2px')
    );

    // Loader must choose exactly one package via matchMedia and inject link.
    add(page.rel + ' 使用 matchMedia(\'print\') 分流', html.includes("matchMedia('print')"));
    add(page.rel + ' 运行时创建 link 样式元素', html.includes("createElement('link')") && html.includes("rel = 'stylesheet'"));
    add(page.rel + ' 屏幕包路径正确（' + page.cssBase + '/screen.css）', html.includes("screen: '" + page.cssBase + '/screen.css\''));
    add(page.rel + ' 打印包路径正确（' + page.cssBase + '/print.css）', html.includes("print: '" + page.cssBase + '/print.css\''));
    add(page.rel + ' 监听媒介变化以支持运行时切换', html.includes("addEventListener('change'") || html.includes('addListener'));

    // No static <link href=...> in source: the cross-medium package must never
    // be eagerly discovered/downloaded by the preload scanner.
    const staticLinks = [...html.matchAll(/<link\b[^>]*>/gi)].map((m) => m[0]);
    add(page.rel + ' 源码中无静态 <link> 样式标签（避免预加载跨媒介包）', staticLinks.length === 0, staticLinks.join(' | '));

    // Document basics.
    add(page.rel + ' 含 doctype / lang=zh-CN / charset / viewport / title',
      /^<!doctype html>/i.test(html) &&
      /<html lang="zh-CN">/.test(html) &&
      /<meta charset="utf-8">/.test(html) &&
      /name="viewport"/.test(html) &&
      /<title>[^<]+<\/title>/.test(html));
  }

  // ---- 5. Only localhost / relative references in shippable assets ------
  const scanFiles = ['index.html', 'examples/segments-24.html', 'examples/segments-37.html', 'css/screen.css', 'css/print.css', 'server.js'];
  const externalRefs = [];
  for (const rel of scanFiles) {
    const content = read(rel);
    const urls = content.match(/https?:\/\/[^\s"'`)<>]+/g) || [];
    for (const url of urls) {
      if (!/^https?:\/\/(127\.0\.0\.1|localhost)([:/]|$)/.test(url)) {
        externalRefs.push(rel + ': ' + url);
      }
    }
  }
  add('交付资产不含外部网络地址（仅允许 localhost）', externalRefs.length === 0, externalRefs.join('; '));

  // ---- 6. Server path-traversal guard exists in source ------------------
  const serverSrc = read('server.js');
  add('server.js 含路径穿越防护', serverSrc.includes('startsWith(siteRoot + path.sep)'));
  add('server.js 默认仅监听 127.0.0.1', serverSrc.includes("process.env.HOST || '127.0.0.1'"));

  return results;
}

function printReport(results) {
  let pass = 0;
  let fail = 0;
  for (const r of results) {
    if (r.status === 'pass') {
      pass += 1;
      console.log('  PASS  [' + r.suite + '] ' + r.name + (r.detail ? '  — ' + r.detail : ''));
    } else {
      fail += 1;
      console.log('  FAIL  [' + r.suite + '] ' + r.name + (r.detail ? '  — ' + r.detail : ''));
    }
  }
  console.log('\n静态检查合计：' + pass + ' 通过，' + fail + ' 失败。');
  return { pass, fail };
}

const invokedDirectly = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (invokedDirectly) {
  console.log('== 静态 / 预算 / 结构检查 ==');
  const results = runStaticChecks();
  const summary = printReport(results);
  process.exit(summary.fail === 0 ? 0 : 1);
}
