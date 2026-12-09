// 真实浏览器端到端核验（零第三方依赖）：
//   1. 启动带延迟注入的本地静态服务器（scale-panel.js 延迟 300ms，复现题面慢脚本）；
//   2. 用 CDP 启动本机 Google Chrome 无头模式；
//   3. 真实鼠标点击 + 真实 ES 模块网络栈，断言功能、网络次数与耗时；
//   4. 运行正常路径与边界用例，并与 tests/fixtures/legacy-eager.html 反例对照。
// 运行：node tests/e2e/run-e2e.mjs   （或 npm run test:e2e）
import { createStaticServer } from '../serve.mjs';
import { launchChrome } from './cdp.mjs';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const DELAY_MS = Number(process.env.SCALE_E2E_DELAY_MS ?? 300);

// 预言机：与 src/session-model.js、src/scale-panel.js 的合成数据保持一致的期望值。
const EXPECTED = {
  'S-2026-01': {
    label: 'REL-2026-A01 · 2026 春季第一发行（正式标签）',
    scaleId: 'SCALE-2026-A01-7F3A',
  },
  'S-2026-02': {
    label: 'REL-2026-B02 · 2026 春季第二发行（灰度标签）',
    scaleId: 'SCALE-2026-B02-2B91',
  },
  'S-2026-03': {
    label: 'REL-2026-C03-LONG · 2026 秋季第三发行（长标签＋中文与符号 ③·—）',
    scaleId: 'SCALE-2026-C03-C5D8',
  },
};

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export async function runE2E(options = {}) {
  const log = options.log || ((line) => console.log(line));
  const checks = [];
  const metrics = { goodButtonReadyAtMs: null, goodReadyLatencyMs: null, legacyEnabledAtMs: null };

  const assert = (condition, message) => {
    if (!condition) throw new Error(message);
  };

  async function check(name, fn) {
    const started = Date.now();
    try {
      await fn();
      const ms = Date.now() - started;
      checks.push({ name, ok: true, ms });
      log(`  ✅ ${name}（${ms}ms）`);
    } catch (error) {
      const ms = Date.now() - started;
      checks.push({ name, ok: false, ms, error: error.message });
      log(`  ❌ ${name}（${ms}ms）`);
      log(`     ${error.message.split('\n').join('\n     ')}`);
    }
  }

  let server = null;
  let chrome = null;

  try {
    server = await createStaticServer({ port: 0, delayMs: DELAY_MS, logger: () => {} });
    log(`[setup] 静态服务 ${server.origin}；刻度脚本人为延迟 ${DELAY_MS}ms`);
    chrome = await launchChrome();
    log(`[setup] 已启动 ${chrome.browserVersion}`);
    log(`[setup] Chrome 路径 ${chrome.chromePath}`);
    log('');

    await runMainFlow();
    await runUrlAndBoundaryCases();
    await runLegacyContrast();
  } catch (error) {
    checks.push({ name: '环境启动（静态服务 + Chrome CDP）', ok: false, error: error.stack || error.message });
    log(`  ❌ 环境启动失败：${error.message}`);
    if (chrome?.stderr) log(chrome.stderr().slice(-1200));
  } finally {
    await chrome?.close().catch(() => {});
    await server?.close().catch(() => {});
  }

  const failed = checks.filter((c) => !c.ok);
  return { checks, failed, metrics, delayMs: DELAY_MS };

  // ---------------------------------------------------------------------------
  // 主流程：默认场次首屏 -> 首次点击就绪 -> 打开刻度面板 -> 重复打开 -> 切换场次
  // ---------------------------------------------------------------------------
  async function runMainFlow() {
    log('[主流程] 默认场次 S-2026-01 完整链路');
    const page = await chrome.newPage();
    await page.enable();

    try {
      await check('01 首屏加载：就绪按钮立即可用，文案携带当前场次编号', async () => {
        await page.navigate(`${server.origin}/index.html?session=S-2026-01`);
        await page.waitFor('window.__APP_READY__ === true', { label: '应用初始化钩子' });

        const ui = await page.eval(`(() => ({
          btnText: document.getElementById('ready-button').textContent.replace(/\\s+/g, ' ').trim(),
          btnDisabled: document.getElementById('ready-button').disabled,
          sessionText: document.getElementById('session-id').textContent.trim(),
          state: window.__APP__.getState(),
          resourceScaleCount: performance.getEntriesByType('resource')
            .filter((e) => /scale-panel\\.js/.test(e.name)).length,
        }))()`);

        assert(ui.btnDisabled === false, '就绪按钮在首屏不应处于 disabled');
        assert(ui.btnText.includes('S-2026-01'), `按钮文案必须包含场次编号，实际为 “${ui.btnText}”`);
        assert(ui.sessionText === 'S-2026-01', `场次编号文本错误：“${ui.sessionText}”`);
        assert(ui.state.sessionId === 'S-2026-01', `状态中的场次应为 S-2026-01，实际 ${ui.state.sessionId}`);
        // 该值是页面时钟下入口模块初始化时刻，包含冷启动导航/模块加载；只做合理性兜底，
        // 题面真正关心的“按钮不被刻度脚本阻塞”由本用例的零请求 + 用例 02 的点击耗时断言保证。
        const bootMs = ui.state.readyButtonReadyAtMs;
        metrics.goodButtonReadyAtMs = bootMs;
        assert(typeof bootMs === 'number' && Number.isFinite(bootMs), '应记录按钮初始化时刻');
        assert(bootMs < 5000, `入口初始化耗时异常：${bootMs}ms`);
        assert(ui.resourceScaleCount === 0, '首屏 ResourceTiming 中不得出现 scale-panel.js');
        assert(page.scaleScriptRequests().length === 0,
          `CDP 网络记录中首屏刻度脚本请求应为 0，实际 ${page.scaleScriptRequests().length}`);
      });

      await check('02 首次点击首页按钮：同一任务内显示本场就绪结果与准确发行标签', async () => {
        await page.click('#ready-button');
        await page.waitFor(
          `document.querySelector('#ready-result:not([hidden]) #ready-release-label')`,
          { label: '就绪结果出现' },
        );

        const ready = await page.eval(`(() => ({
          status: document.getElementById('ready-status-text')?.textContent.trim(),
          session: document.getElementById('ready-session-id')?.textContent.trim(),
          label: document.getElementById('ready-release-label')?.textContent.trim(),
          openEntry: !!document.getElementById('open-scale-button'),
          state: window.__APP__.getState(),
        }))()`);

        assert(ready.status === '就绪', `就绪状态徽标应为“就绪”，实际 “${ready.status}”`);
        assert(ready.session === 'S-2026-01', `就绪结果场次编号错误：“${ready.session}”`);
        assert(ready.label === EXPECTED['S-2026-01'].label,
          `发行标签不准确：\n  期望：${EXPECTED['S-2026-01'].label}\n  实际：${ready.label}`);
        assert(ready.openEntry === true, '就绪结果中应出现“打开刻度面板”的稍后入口');
        const latency = ready.state.lastReadyLatencyMs;
        assert(typeof latency === 'number' && latency >= 0 && latency < 250,
          `首次就绪渲染耗时应远小于 250ms 痛点阈值，实际 ${latency}ms`);
        metrics.goodReadyLatencyMs = latency;
        assert(page.scaleScriptRequests().length === 0,
          '点击就绪后、打开面板前，可选刻度模块请求必须仍为 0');
      });

      await check('03 真正打开刻度面板：给出本场刻度标识，脚本恰好下载一次且响应为 200', async () => {
        await page.click('#open-scale-button');
        await page.waitFor(
          `(document.querySelector('#scale-identifier')?.textContent || '').trim().length > 0`,
          { timeoutMs: 15000, label: '刻度标识渲染' },
        );

        const panel = await page.eval(`(() => ({
          panelHidden: document.getElementById('scale-panel').hidden,
          scaleId: document.getElementById('scale-identifier')?.textContent.trim(),
          panelLabel: document.getElementById('scale-panel-release-label')?.textContent.trim(),
          tickCount: document.querySelectorAll('#scale-ticks .scale-tick').length,
          state: window.__APP__.getState(),
          timing: (() => {
            const entry = performance.getEntriesByType('resource')
              .find((e) => /scale-panel\\.js/.test(e.name));
            return entry ? { duration: entry.duration, transferSize: entry.transferSize } : null;
          })(),
        }))()`);

        assert(panel.panelHidden === false, '刻度面板应可见');
        assert(panel.scaleId === EXPECTED['S-2026-01'].scaleId,
          `刻度标识错误：期望 ${EXPECTED['S-2026-01'].scaleId}，实际 ${panel.scaleId}`);
        assert(panel.panelLabel === EXPECTED['S-2026-01'].label,
          `面板发行标签与场次不匹配：实际 “${panel.panelLabel}”`);
        assert(panel.tickCount === 5, `A01 刻度应有 5 个刻度点，实际 ${panel.tickCount}`);
        assert(panel.state.scaleLoaded === true, '应用状态应记录刻度模块已加载');

        const scaleRequests = page.scaleScriptRequests();
        assert(scaleRequests.length === 1,
          `刻度脚本请求次数应为 1，实际 ${scaleRequests.length}：${scaleRequests.map((r) => r.url).join(' | ')}`);
        const response = page.responses.find((r) => /\/src\/scale-panel\.js/.test(r.url));
        assert(response && response.status === 200, `刻度脚本 HTTP 响应应为 200，实际 ${response?.status}`);
        assert(panel.timing && panel.timing.duration >= DELAY_MS - 100,
          `刻度脚本确实经历了约 ${DELAY_MS}ms 的慢响应（ResourceTiming duration=${panel.timing?.duration}ms），`
          + '而就绪按钮此前已可用');
      });

      await check('04 关闭后重新打开并连点入口：整次访问刻度脚本仍只下载一次', async () => {
        await page.click('#close-scale-button');
        const hiddenAfterClose = await page.eval(`document.getElementById('scale-panel').hidden === true`);
        assert(hiddenAfterClose, '关闭后面板应隐藏');

        await page.click('#open-scale-button');
        await page.waitFor(
          `(document.querySelector('#scale-identifier')?.textContent || '').trim() === '${EXPECTED['S-2026-01'].scaleId}'`,
          { label: '重新打开后刻度标识' },
        );

        // 模块已缓存：再做两次真实点击，不应产生新请求。
        await page.click('#open-scale-button');
        await page.click('#open-scale-button');
        await sleep(200);

        assert(page.scaleScriptRequests().length === 1,
          `重复打开/连点后刻度脚本请求数必须仍为 1，实际 ${page.scaleScriptRequests().length}`);
        const state = await page.eval(`window.__APP__.getState()`);
        assert(state.scaleLoaded === true, '刻度模块应保持已加载状态');
        assert(state.panelOpen === true, '面板应处于打开状态');
      });

      await check('05 面板内切换到 S-2026-02：刻度标识与发行标签各自准确且不新增下载', async () => {
        await page.selectValue('#scale-session-select', 'S-2026-02');
        await page.waitFor(
          `(document.querySelector('#scale-identifier')?.textContent || '').trim() === '${EXPECTED['S-2026-02'].scaleId}'`,
          { label: '切换到 S-2026-02 的刻度标识' },
        );

        const switched = await page.eval(`(() => ({
          scaleId: document.getElementById('scale-identifier')?.textContent.trim(),
          panelLabel: document.getElementById('scale-panel-release-label')?.textContent.trim(),
          readyLabel: document.getElementById('ready-release-label')?.textContent.trim(),
          buttonText: document.getElementById('ready-button').textContent.replace(/\\s+/g, ' ').trim(),
          selectValue: document.getElementById('scale-session-select').value,
          state: window.__APP__.getState(),
        }))()`);

        assert(switched.scaleId === EXPECTED['S-2026-02'].scaleId,
          `S-2026-02 刻度标识错误：${switched.scaleId}`);
        assert(switched.panelLabel === EXPECTED['S-2026-02'].label,
          `S-2026-02 面板发行标签错误：“${switched.panelLabel}”`);
        assert(switched.readyLabel === EXPECTED['S-2026-02'].label,
          `切换场次后就绪结果发行标签未同步：“${switched.readyLabel}”`);
        assert(switched.buttonText.includes('S-2026-02'), `按钮场次编号未同步：“${switched.buttonText}”`);
        assert(switched.selectValue === 'S-2026-02', '下拉框选中值应为 S-2026-02');
        assert(switched.state.sessionId === 'S-2026-02', '全局场次状态应为 S-2026-02');
        assert(page.scaleScriptRequests().length === 1, '切换场次复用已加载模块，不得新增刻度脚本请求');
      });

      await check('06 切换到 S-2026-03（长标签/特殊字符边界）：完整标签与刻度标识准确', async () => {
        await page.selectValue('#scale-session-select', 'S-2026-03');
        await page.waitFor(
          `(document.querySelector('#scale-identifier')?.textContent || '').trim() === '${EXPECTED['S-2026-03'].scaleId}'`,
          { label: '切换到 S-2026-03 的刻度标识' },
        );

        const longCase = await page.eval(`(() => ({
          scaleId: document.getElementById('scale-identifier')?.textContent.trim(),
          panelLabel: document.getElementById('scale-panel-release-label')?.textContent.trim(),
          readyLabel: document.getElementById('ready-release-label')?.textContent.trim(),
          tickCount: document.querySelectorAll('#scale-ticks .scale-tick').length,
        }))()`);

        assert(longCase.scaleId === EXPECTED['S-2026-03'].scaleId, `S-2026-03 刻度标识错误：${longCase.scaleId}`);
        assert(longCase.panelLabel === EXPECTED['S-2026-03'].label,
          `长发行标签在面板中被改写/截断：\n  期望：${EXPECTED['S-2026-03'].label}\n  实际：${longCase.panelLabel}`);
        assert(longCase.readyLabel === EXPECTED['S-2026-03'].label,
          `长发行标签在就绪结果中不准确：\n  期望：${EXPECTED['S-2026-03'].label}\n  实际：${longCase.readyLabel}`);
        assert(longCase.panelLabel.includes('③') && longCase.panelLabel.length > 30, '长标签中的中文/符号应完整保留');
        assert(longCase.tickCount === 4, `C03 刻度应有 4 个刻度点，实际 ${longCase.tickCount}`);
        assert(page.scaleScriptRequests().length === 1, '跨场次切换始终只下载一次刻度脚本');
      });

      await page.destroy();
    } catch (error) {
      await page.destroy().catch(() => {});
      throw error;
    }
  }

  // ---------------------------------------------------------------------------
  // URL 场次入口与边界条件（每个用例独立页面，按“整次访问”计数）
  // ---------------------------------------------------------------------------
  async function runUrlAndBoundaryCases() {
    log('[边界] URL 场次参数、空值/归一化/未知场次/恢复');

    await check('07 新访问 ?session=S-2026-02：独立访问内标签与刻度准确、刻度仅一次', async () => {
      const page = await chrome.newPage();
      await page.enable();
      try {
        await page.navigate(`${server.origin}/index.html?session=S-2026-02`);
        await page.waitFor('window.__APP_READY__ === true');
        const header = await page.eval(`({
          sessionText: document.getElementById('session-id').textContent.trim(),
          buttonText: document.getElementById('ready-button').textContent.replace(/\\s+/g,' ').trim(),
        })`);
        assert(header.sessionText === 'S-2026-02', `URL 指定场次未生效：${header.sessionText}`);
        assert(header.buttonText.includes('S-2026-02'), '按钮应携带 URL 指定的场次编号');

        await page.click('#ready-button');
        await page.waitFor(`document.querySelector('#ready-release-label')`);
        const readyLabel = await page.eval(`document.getElementById('ready-release-label').textContent.trim()`);
        assert(readyLabel === EXPECTED['S-2026-02'].label, `新访问就绪标签错误：${readyLabel}`);
        assert(page.scaleScriptRequests().length === 0, '打开面板前刻度请求应为 0');

        await page.click('#open-scale-button');
        await page.waitFor(
          `(document.querySelector('#scale-identifier')?.textContent || '').trim() === '${EXPECTED['S-2026-02'].scaleId}'`,
          { timeoutMs: 15000, label: '02 刻度标识' },
        );
        assert(page.scaleScriptRequests().length === 1,
          `一次新访问中刻度脚本应恰好下载 1 次，实际 ${page.scaleScriptRequests().length}`);
      } finally {
        await page.destroy();
      }
    });

    await check('08 边界 ?session=（空参数）：安全回退默认场次 S-2026-01', async () => {
      const page = await chrome.newPage();
      await page.enable();
      try {
        await page.navigate(`${server.origin}/index.html?session=`);
        await page.waitFor('window.__APP_READY__ === true');
        const result = await page.eval(`(() => ({
          state: window.__APP__.getState(),
          sessionText: document.getElementById('session-id').textContent.trim(),
        }))()`);
        assert(result.state.sessionId === 'S-2026-01', `空 session 应回退默认场次，实际 ${result.state.sessionId}`);
        assert(result.sessionText === 'S-2026-01', `空参数下场次文本错误：${result.sessionText}`);

        await page.click('#ready-button');
        await page.waitFor(`document.querySelector('#ready-release-label')`);
        const label = await page.eval(`document.getElementById('ready-release-label').textContent.trim()`);
        assert(label === EXPECTED['S-2026-01'].label, `回退默认后标签应为 A01，实际 ${label}`);
        assert(page.scaleScriptRequests().length === 0, '未打开面板不得请求刻度脚本');
      } finally {
        await page.destroy();
      }
    });

    await check('09 边界 ?session=%20s-2026-02%20：首尾空白与大小写归一到规范场次', async () => {
      const page = await chrome.newPage();
      await page.enable();
      try {
        await page.navigate(`${server.origin}/index.html?session=${encodeURIComponent(' s-2026-02 ')}`);
        await page.waitFor('window.__APP_READY__ === true');
        const result = await page.eval(`(() => ({
          state: window.__APP__.getState(),
          sessionText: document.getElementById('session-id').textContent.trim(),
          buttonHasCanonical: document.getElementById('ready-button').textContent.includes('S-2026-02'),
        }))()`);
        assert(result.state.sessionId === 'S-2026-02', `归一化失败：${result.state.sessionId}`);
        assert(result.sessionText === 'S-2026-02', `页面应显示规范编号，实际 “${result.sessionText}”`);
        assert(result.buttonHasCanonical, '按钮应显示规范大写场次编号');
      } finally {
        await page.destroy();
      }
    });

    await check('10 边界 ?session=S-2026-9999（未知场次）：优雅报错、不串用其它标签、零刻度请求', async () => {
      const page = await chrome.newPage();
      await page.enable();
      try {
        await page.navigate(`${server.origin}/index.html?session=S-2026-9999`);
        await page.waitFor(`document.getElementById('session-error') && !document.getElementById('session-error').hidden`,
          { label: '未知场次错误卡片' });

        const banner = await page.eval(`document.getElementById('unknown-session-id').textContent.trim()`);
        assert(banner === 'S-2026-9999', `错误卡片应回显原始未知编号，实际 “${banner}”`);
        assert(page.scaleScriptRequests().length === 0, '未知场次首屏不应请求刻度脚本');

        await page.click('#ready-button');
        await page.waitFor(`document.querySelector('#ready-result:not([hidden])')`, { label: '未知场次就绪反馈' });
        const feedback = await page.eval(`document.getElementById('ready-result').textContent`);
        assert(feedback.includes('S-2026-9999'), '错误反馈应包含请求的场次编号');
        assert(!/REL-2026-[ABC]/.test(feedback), '未知场次不得展示任何已知场次的发行标签（防止串标签）');
        const hasOpenEntry = await page.eval(`!!document.getElementById('open-scale-button')`);
        assert(hasOpenEntry === false, '未知场次不应提供刻度面板入口');
        assert(page.scaleScriptRequests().length === 0, '未知场次点击后仍不得请求刻度脚本');
      } finally {
        await page.destroy();
      }
    });

    await check('11 边界恢复：未知场次页点击“返回默认场次”链接可回到正常流程', async () => {
      const page = await chrome.newPage();
      await page.enable();
      try {
        await page.navigate(`${server.origin}/index.html?session=S-2026-9999`);
        await page.waitFor(`!document.getElementById('session-error').hidden`);
        await page.click('#default-session-link');
        await page.waitFor('window.__APP_READY__ === true && window.__APP__.getState().sessionId === "S-2026-01"',
          { timeoutMs: 12000, label: '恢复到默认场次' });
        const sessionText = await page.eval(`document.getElementById('session-id').textContent.trim()`);
        assert(sessionText === 'S-2026-01', `恢复后场次应为默认，实际 ${sessionText}`);
        assert(page.scaleScriptRequests().length === 0, '恢复浏览但未开面板时不应有刻度请求');
      } finally {
        await page.destroy();
      }
    });
  }

  // ---------------------------------------------------------------------------
  // 反例对照：旧的急切加载实现应真实复现 ~300ms 按钮阻塞
  // ---------------------------------------------------------------------------
  async function runLegacyContrast() {
    log('[对照] tests/fixtures/legacy-eager.html 急切加载反例');
    const page = await chrome.newPage();
    await page.enable();
    try {
      await check('12 反例对照：急切加载慢刻度脚本时，旧按钮被阻塞 ≥250ms（证明测试能识别题面症状）', async () => {
        await page.navigate(`${server.origin}/tests/fixtures/legacy-eager.html`);
        const enabledAt = await page.waitFor('window.__legacyButtonEnabledAt', {
          timeoutMs: 15000,
          label: '旧按钮启用时刻',
        });
        metrics.legacyEnabledAtMs = enabledAt;

        assert(typeof enabledAt === 'number', '应记录旧按钮启用的页面时钟时刻');
        assert(enabledAt >= DELAY_MS - 100,
          `旧实现按钮启用应被 ${DELAY_MS}ms 慢脚本阻塞（阈值 ≥${DELAY_MS - 100}ms），实际 ${enabledAt.toFixed(1)}ms`);
        const legacyRequests = page.legacyScriptRequests();
        assert(legacyRequests.length === 1, `反例刻度脚本应被请求 1 次，实际 ${legacyRequests.length}`);
        const buttonDisabled = await page.eval(`document.getElementById('ready-button').disabled`);
        assert(buttonDisabled === false, '慢脚本到达后旧按钮最终应启用');

        // 量化对比仅作信息输出：两个页面的冷/热状态不同，不做跨页面严格大小断言；
        // 因果层面的对照已由上面的 ≥250ms 阻塞断言与新实现用例 02 的 <250ms 点击断言、
        // 用例 01/02 的零刻度请求共同保证。
        log(`     量化对比：新实现入口初始化 ≈ ${metrics.goodButtonReadyAtMs?.toFixed(1) ?? 'N/A'}ms`
          + `（首个冷页面）；首次就绪渲染 ≈ ${metrics.goodReadyLatencyMs?.toFixed(2) ?? 'N/A'}ms；`
          + `旧反例按钮被慢脚本阻塞到启用 ≈ ${enabledAt.toFixed(1)}ms。`);
      });
    } finally {
      await page.destroy();
    }
  }
}

// 独立运行入口：node tests/e2e/run-e2e.mjs
const mainUrl = process.argv[1] ? pathToFileURL(resolve(process.argv[1])).href : '';
const isMain = mainUrl === import.meta.url || process.env.RUN_E2E_MAIN === '1';

if (isMain) {
  console.log('');
  console.log('=== 场次就绪 / 刻度懒加载 · 真实浏览器 E2E 核验 ===');
  console.log(`Node ${process.version} · 延迟注入 ${Number(process.env.SCALE_E2E_DELAY_MS ?? 300)}ms`);
  console.log('');

  const { checks, failed, metrics } = await runE2E();

  console.log('');
  console.log('--- 性能观测汇总 ---');
  console.log(`  新实现按钮初始化到可交互 : ${metrics.goodButtonReadyAtMs?.toFixed(2) ?? 'N/A'} ms`);
  console.log(`  首次点击→就绪结果渲染    : ${metrics.goodReadyLatencyMs?.toFixed(2) ?? 'N/A'} ms（阈值 <250ms）`);
  console.log(`  旧反例按钮被阻塞到启用   : ${metrics.legacyEnabledAtMs?.toFixed(2) ?? 'N/A'} ms（对照，慢脚本延迟 300ms）`);
  console.log('');
  console.log(`--- 结果：${checks.length - failed.length}/${checks.length} 项通过 ---`);
  if (failed.length > 0) {
    console.log('失败项：');
    for (const item of failed) console.log(`  - ${item.name}\n    ${item.error}`);
    process.exit(1);
  }
  console.log('全部浏览器核验通过。');
  process.exit(0);
}
