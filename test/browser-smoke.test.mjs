// 真实浏览器冒烟测试（可选、环境自适应）：
// 启动 localhost 静态服务器 -> 用本机 Chrome/Chromium 无头模式打开 index.html
// -> 等待页面自动冷走读与自检 -> 对渲染后的 DOM 做断言。
// 找不到浏览器时整个测试 skip；也可用 CHROME_BIN=/path/to/browser 指定。
import { describe, test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import { startStaticServer } from './helpers/static-server.mjs';

const CHROME_CANDIDATES = [
  process.env.CHROME_BIN,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
  '/usr/bin/google-chrome',
  '/usr/bin/google-chrome-stable'
].filter(Boolean);

function findBrowser() {
  return CHROME_CANDIDATES.find((candidate) => {
    try { return existsSync(candidate); } catch { return false; }
  }) ?? null;
}

function runHeadlessDump(browser, url, profileDir) {
  const args = [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--no-sandbox',
    '--disable-extensions',
    '--disable-background-networking',
    `--user-data-dir=${profileDir}`,
    `--disk-cache-dir=${join(profileDir, 'cache')}`,
    '--virtual-time-budget=15000',
    '--dump-dom',
    url
  ];
  return new Promise((resolve, reject) => {
    const child = spawn(browser, args, { stdio: ['ignore', 'pipe', 'pipe'] });
    let stdout = '';
    let stderr = '';
    const timer = setTimeout(() => {
      child.kill('SIGKILL');
      reject(new Error(`无头浏览器 60s 超时。stderr 尾部：${stderr.slice(-800)}`));
    }, 60000);
    child.stdout.on('data', (chunk) => { stdout += chunk.toString('utf8'); });
    child.stderr.on('data', (chunk) => { stderr += chunk.toString('utf8'); });
    child.on('error', (error) => { clearTimeout(timer); reject(error); });
    child.on('close', (code) => {
      clearTimeout(timer);
      resolve({ code, stdout, stderr });
    });
  });
}

describe('真实浏览器入口冒烟（Chrome headless）', () => {
  const browser = findBrowser();
  let server;
  let profileDir;

  before(async () => {
    server = await startStaticServer();
    profileDir = mkdtempSync(join(tmpdir(), 'museum-i18n-chrome-'));
  });

  after(async () => {
    await server.stop();
    if (profileDir) rmSync(profileDir, { recursive: true, force: true });
  });

  test('index.html 冷走读：24 张展签渲染本厅译文、计量 2176、14 项自检全过、无德语请求', { timeout: 90000 }, async (t) => {
    if (!browser) {
      t.skip('未找到 Chrome/Chromium（可设置 CHROME_BIN），跳过浏览器冒烟');
      return;
    }
    t.diagnostic(`使用浏览器：${browser}`);
    const { code, stdout, stderr } = await runHeadlessDump(browser, `${server.url}index.html`, profileDir);
    assert.equal(code, 0, `Chrome 退出码 ${code}；stderr 尾部：${stderr.slice(-1200)}`);
    const dom = stdout;

    // 预算计量与状态徽章。
    assert.match(dom, /<b id="byte-total">2176<\/b>/, '页面计量应显示 2176 B');
    assert.match(dom, /恰好 2176\/2176 B/, '应显示恰好达标徽章');
    assert.match(dom, /id="stat-de">未请求</, '德语展状态应为“未请求”');

    // 六类路由的真实法语译文都应出现在渲染后的卡片中。
    assert.ok(dom.includes('La salle des origines'), '第一厅 a 应显示补充包译文');
    assert.ok(dom.includes('La nouvelle galerie — Lumière, numérique et création contemporaine'),
      '第二厅 a 应显示新版主包译文');
    assert.ok(dom.includes('Le canot d’écorce — Savoir-faire ancestral des Premières Nations'),
      '第一厅 b 应显示 hall1 主包译文');
    assert.ok(dom.includes('L’œuvre interactive — Le dialogue entre la matière et l’écran'),
      '第二厅 b 应显示 hall2 主包译文');
    assert.ok(dom.includes('Carte des salles — Suivez les étiquettes du pavillon.'),
      'c 应显示通用包译文');

    // 每张卡片都带来源标注，且关键来源包 id 出现在 DOM。
    for (const id of ['fr-CA.common', 'fr-CA.supplement', 'fr-CA.hall1.main', 'fr-CA.hall2.main']) {
      assert.ok(dom.includes(id), `DOM 中应出现来源包 ${id}`);
    }
    // 德语包只允许出现在静态清单中，不允许进入资源台账（见下方 log-body 断言）。
    const logBodyMatch = dom.match(/<tbody id="log-body">([\s\S]*?)<\/tbody>/);
    assert.ok(logBodyMatch, '应能找到资源台账 tbody');
    const logRows = (logBodyMatch[1].match(/<tr class="log-row/g) ?? []).length;
    assert.equal(logRows, 4, `资源台账应有 4 条行，实际 ${logRows}`);
    assert.ok(!logBodyMatch[1].includes('de.main'), '资源台账中不得有德语包请求行');

    // 页面自检汇总：collectWalkChecks 对 24 张默认流产出 14 项检查。
    assert.match(dom, /全部 14 项检查通过/, '页面自检应全部通过');
    const failItems = (dom.match(/<li class="fail">/g) ?? []).length;
    assert.equal(failItems, 0, '自检列表不应有失败项');

    // 24 张展签卡片全部渲染（含入场动画节点）。
    const cards = (dom.match(/<article class="label-card hall-h[12]"/g) ?? []).length;
    assert.equal(cards, 24, `应渲染 24 张展签卡片，实际 ${cards}`);
  });
});
