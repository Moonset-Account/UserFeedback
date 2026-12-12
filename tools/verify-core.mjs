/**
 * 一键验收的可执行核心。
 *
 * - `runVerify()` 用真实 headless Chrome 走完题面场景，返回检查清单。
 * - `node tools/verify.mjs` 以 CLI 形式运行并打印可读结果。
 *
 * 只使用 127.0.0.1 与合成数据，不访问任何外部目标。
 */
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { once } from 'node:events';

import { createServer } from '../server.mjs';
import { buildSite } from './build-blocks.mjs';
import { BLOCK_BYTES } from '../lib/blocks.mjs';
import { connect, launchChrome, openPage } from '../tests/helpers/browser.mjs';

const READY = 'document.documentElement.dataset.entryReady === "true"';
const SNAP = 'window.__press.snapshot()';

export async function runVerify({ port = 0, log = () => {} } = {}) {
  const results = [];
  const check = (label, ok, detail) => {
    results.push({ label, ok, detail: detail ?? '' });
    log(`${ok ? '✔' : '✖'} ${label}${detail ? ` — ${detail}` : ''}`);
  };

  const workDir = fs.mkdtempSync(path.join(os.tmpdir(), 'press-verify-'));
  buildSite({ publicDir: workDir, releaseDir: path.join(workDir, 'releases') });

  const server = createServer({ publicDir: workDir });
  server.listen(port, '127.0.0.1');
  await once(server, 'listening');
  const origin = `http://127.0.0.1:${server.address().port}`;
  log(`本地服务：${origin}\n`);

  const browser = await launchChrome();
  const cdp = connect(browser.wsUrl);
  await cdp.ready;

  async function openEntry(rev) {
    const page = await openPage(cdp);
    await page.goto(`${origin}/entry/${rev}/`);
    await page.waitUntil(READY);
    return page;
  }

  try {
    log('【场景 1】入口可读：零可选请求');
    const oldPage = await openEntry('R1');
    const newPageTab = await openEntry('R2');
    await new Promise((resolve) => setTimeout(resolve, 200));
    check('旧页入口可读且零块请求', oldPage.blockRequests().length === 0);
    check('新页入口可读且零块请求', newPageTab.blockRequests().length === 0);
    check(
      '两页各自烘焙本页修订号',
      (await oldPage.evaluate('document.getElementById("fs-rev").textContent')) === 'R1' &&
        (await newPageTab.evaluate('document.getElementById("fs-rev").textContent')) === 'R2',
    );

    log('\n【场景 2】旧页先开、新页后开，交错三开三关');
    await oldPage.click('#toggle');
    await oldPage.waitUntil(
      'window.__press.snapshot().open && window.__press.snapshot().verifiedRev === "R1"',
    );
    await newPageTab.click('#toggle');
    await newPageTab.waitUntil(
      'window.__press.snapshot().open && window.__press.snapshot().verifiedRev === "R2"',
    );

    for (let i = 0; i < 3; i += 1) {
      for (const [page, rev] of [
        [oldPage, 'R1'],
        [newPageTab, 'R2'],
      ]) {
        await page.click('#toggle');
        await page.waitUntil('window.__press.snapshot().open === false');
        await page.click('#toggle');
        await page.waitUntil(
          `window.__press.snapshot().open && window.__press.snapshot().paneRev === ${JSON.stringify(rev)}`,
        );
      }
    }

    const oldSnap = await oldPage.evaluate(SNAP);
    const newSnap = await newPageTab.evaluate(SNAP);
    check(
      '旧页始终用 R1 同代块',
      oldPage.blockRequests().every((r) => /\/releases\/R1\.(layout|verify)\.bin$/.test(r.url)) &&
        oldSnap.paneRev === 'R1' &&
        oldSnap.paneGeneration === '1',
      JSON.stringify({ paneRev: oldSnap.paneRev, gen: oldSnap.paneGeneration }),
    );
    check(
      '新页始终用 R2 同代块',
      newPageTab.blockRequests().every((r) => /\/releases\/R2\.(layout|verify)\.bin$/.test(r.url)) &&
        newSnap.paneRev === 'R2' &&
        newSnap.paneGeneration === '2',
      JSON.stringify({ paneRev: newSnap.paneRev, gen: newSnap.paneGeneration }),
    );
    check(
      '首屏修订号与校签修订号一致',
      (await oldPage.evaluate('document.getElementById("fs-rev").textContent')) === oldSnap.paneRev &&
        (await newPageTab.evaluate('document.getElementById("fs-rev").textContent')) === newSnap.paneRev,
    );
    check(
      '每页三开三关后仍只取 2 个块请求',
      oldSnap.blockRequests === 2 && newSnap.blockRequests === 2,
      `旧页 ${oldSnap.blockRequests} 次 / 新页 ${newSnap.blockRequests} 次`,
    );
    check(
      '每页功能正文上限 8192 字节',
      oldSnap.blockBytes === 8192 && newSnap.blockBytes === 8192,
      `旧页 ${oldSnap.blockBytes}B / 新页 ${newSnap.blockBytes}B`,
    );

    const sizes = await oldPage.blockResponseSizes();
    check(
      '每个块线上传输 4096 字节',
      sizes.length === 2 && sizes.every((s) => s.bytes === BLOCK_BYTES),
      sizes.map((s) => `${path.basename(new URL(s.url).pathname)}=${s.bytes}B`).join(' '),
    );

    await oldPage.close();
    await newPageTab.close();

    log('\n【场景 3】入口可读但发布物被跨代替换：拒绝打开校签');
    const r2Layout = fs.readFileSync(path.join(workDir, 'releases', 'R2.layout.bin'));
    const r2Verify = fs.readFileSync(path.join(workDir, 'releases', 'R2.verify.bin'));
    const r1Layout = path.join(workDir, 'releases', 'R1.layout.bin');
    const r1Verify = path.join(workDir, 'releases', 'R1.verify.bin');
    const backupLayout = fs.readFileSync(r1Layout);
    const backupVerify = fs.readFileSync(r1Verify);
    fs.writeFileSync(r1Layout, r2Layout);
    fs.writeFileSync(r1Verify, r2Verify);

    const tamperedPage = await openEntry('R1');
    await tamperedPage.click('#toggle');
    await tamperedPage.waitUntil('window.__press.snapshot().lastError !== null');
    const tampered = await tamperedPage.evaluate(SNAP);
    const listed = await tamperedPage.evaluate(
      'Array.from(document.querySelectorAll("#pane-error-list li")).map((li) => li.textContent).join(" | ")',
    );
    check('校签未打开', tampered.open === false);
    check('拒绝原因可读', /ENTRY_REV_MISMATCH/.test(listed), listed.slice(0, 160));
    check(
      '未渲染任何功能正文',
      (await tamperedPage.evaluate('document.querySelectorAll("#pane-cells .cell").length')) === 0,
    );
    await tamperedPage.close();

    fs.writeFileSync(r1Layout, backupLayout);
    fs.writeFileSync(r1Verify, backupVerify);
  } finally {
    cdp.close();
    await browser.close();
    await new Promise((resolve) => server.close(resolve));
    fs.rmSync(workDir, { recursive: true, force: true, maxRetries: 5 });
  }

  const failures = results.filter((r) => !r.ok).length;
  log(`\n共 ${results.length} 项检查，失败 ${failures} 项。`);
  return { results, failures, origin };
}
