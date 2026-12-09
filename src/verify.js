/**
 * verify.js — 题面场景的浏览器端自动核验器。
 *
 * 执行流程与题面一一对应：
 *  阶段 A：32 个组件、默认顺序（具名 → 无名），对 share-card-01 连续 32 次真实点击
 *          “加上/移去标题”；每一步都立即读取导出面板文本/JSON，断言标题来源、
 *          插槽画面顺序、草稿零泄漏，并对其余 31 张卡片做节点身份 + 位置 +
 *          独立 MutationObserver 三重稳定性计数。
 *  阶段 B：切到 45 个组件、交换两种插槽显示顺序，再对同一目标重复 32 次；
 *          其余 44 张卡片同样保持原位（扰动计数必须为 0）。
 *
 * 核验对象是同源 iframe 中真实加载的 index.html 入口（真实按钮事件、真实导出面板），
 * 不是另写的一套模拟 UI。
 */

import { findDraftLeaks, findForbiddenKeys } from './share-model.js';

const TARGET_ID = 'share-card-01';
const TOGGLES_PER_PHASE = 32;
const COUNT_A = 32;
const COUNT_B = 45;
const ORDER_NAMED_FIRST = ['named', 'default'];
const ORDER_DEFAULT_FIRST = ['default', 'named'];

const frame = document.getElementById('appFrame');
const runBtn = document.getElementById('runBtn');
const runStateEl = document.getElementById('runState');
const reportEl = document.getElementById('report');
const verdictEl = document.getElementById('verdict');
const checkListEl = document.getElementById('checkList');

const sleepTick = () => new Promise((resolve) => setTimeout(resolve, 0));

function escapeRegExp(value) {
  return String(value).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function extractCardBlock(exportText, cardId) {
  const re = new RegExp(`\\[\\d+\\/\\d+\\] ${escapeRegExp(cardId)}[\\s\\S]*?(?=\\n-{10,})`);
  const match = exportText.match(re);
  return match ? match[0] : null;
}

function orderMarkers(order) {
  // 文本行形如「〔具名插槽 #meta｜#meta〕内容」「〔无名插槽（默认插槽）｜default〕内容」，
  // 用开括号 + 标签前缀定位，避免把插槽名后缀算进标记。
  return order.map((kind) => (kind === 'named' ? '〔具名插槽 #meta｜' : '〔无名插槽（默认插槽）｜'));
}

let running = false;

async function waitForStudio(win, timeoutMs = 12000) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    if (win.ShareStudio?.store && win.document?.getElementById('previewList')) {
      return win.ShareStudio;
    }
    await sleepTick();
  }
  throw new Error(
    'iframe 内的 index.html 未就绪：请确认通过本地静态服务打开（例如 python3 -m http.server 8123），' +
      '而不是直接用 file:// 打开 verify.html（ES 模块在 file:// 下会被浏览器拦截）。',
  );
}

async function runVerification() {
  if (running) return;
  running = true;
  runBtn.disabled = true;
  runStateEl.textContent = '核验进行中…';
  verdictEl.className = '';
  verdictEl.dataset.verdict = 'running';
  verdictEl.textContent = '核验进行中…';
  checkListEl.innerHTML = '';

  const logLines = [];
  const checks = [];
  const renderLog = () => { reportEl.textContent = logLines.join('\n'); };
  const check = (name, pass, detail = '') => {
    checks.push({ name, pass: !!pass, detail });
    logLines.push(`${pass ? 'PASS' : 'FAIL'}  ${name}${detail ? `  —— ${detail}` : ''}`);
    renderLog();
    const li = document.createElement('li');
    li.className = pass ? 'pass' : 'fail';
    const mark = document.createElement('span');
    mark.className = 'mark';
    mark.textContent = pass ? '✓' : '✗';
    const body = document.createElement('span');
    body.textContent = name;
    if (detail) {
      const d = document.createElement('span');
      d.className = 'detail';
      d.textContent = `（${detail}）`;
      body.appendChild(document.createTextNode(' '));
      body.appendChild(d);
    }
    li.append(mark, body);
    checkListEl.appendChild(li);
  };
  const log = (line) => { logLines.push(line); renderLog(); };

  const startedAt = new Date().toISOString();
  const timings = { phaseA: null, phaseB: null, maxStepMs: 0 };
  const phases = {};
  let fatal = null;
  let observer = null;

  try {
    log(`[${startedAt}] 等待真实入口 index.html 在 iframe 中就绪…`);
    const studio = await waitForStudio(frame.contentWindow);
    const win = frame.contentWindow;
    const doc = frame.contentDocument;
    const listEl = doc.getElementById('previewList');
    const outputEl = doc.getElementById('exportOutput');
    const store = studio.store;

    // —— 独立观测器：不使用应用自带 monitor 的自报数据 ——
    const rootEvents = [];
    observer = new win.MutationObserver((records) => {
      for (const record of records) {
        for (const node of record.addedNodes) {
          if (node.nodeType === 1 && node.matches?.('[data-card-id]')) {
            rootEvents.push({ type: 'added', id: node.dataset.cardId, uid: node.dataset.instanceUid, at: performance.now() });
          }
        }
        for (const node of record.removedNodes) {
          if (node.nodeType === 1 && node.matches?.('[data-card-id]')) {
            rootEvents.push({ type: 'removed', id: node.dataset.cardId, uid: node.dataset.instanceUid, at: performance.now() });
          }
        }
      }
    });
    observer.observe(listEl, { childList: true, subtree: true });

    const cardRoot = (id) => listEl.querySelector(`[data-card-id="${CSS.escape(id)}"]`);
    // HTMLCollection 没有 indexOf，统一用数组化的子节点序号。
    const childIndex = (root) => [...listEl.children].indexOf(root);

    /**
     * 执行一个完整阶段：先通过真实 UI 建立场景，再做 32 次切换与逐步断言。
     */
    async function runPhase(phaseKey, cfg) {
      const phaseStarted = performance.now();
      log(`\n===== 阶段 ${phaseKey}：数量=${cfg.count}，目标=${TARGET_ID}，初始顺序=${cfg.order.join('→')} =====`);

      // 1) 通过界面控件把数量与顺序重置/设置到本阶段要求（真实点击）。
      const countBtn = doc.querySelector(`#countSeg [data-count="${cfg.count}"]`);
      if (!countBtn) throw new Error('找不到数量切换按钮');
      countBtn.click();
      await sleepTick();

      if (store.slotOrder.join('+') !== cfg.order.join('+')) {
        doc.getElementById('swapOrderBtn').click();
        await sleepTick();
      }
      // 再等一拍，确保 MutationObserver 投递完设置期事件。
      await sleepTick();

      const cardCountOk = store.cards.length === cfg.count
        && listEl.querySelectorAll('.share-card').length === cfg.count;
      check(`阶段${phaseKey} 场景建立：组件数=${cfg.count}（store=${store.cards.length}, DOM=${listEl.querySelectorAll('.share-card').length}）`,
        cardCountOk);
      check(`阶段${phaseKey} 插槽顺序已设置为 ${cfg.order.join(' → ')}`,
        store.slotOrder.join('+') === cfg.order.join('+'),
        `实际 ${store.slotOrder.join(' → ')}`);

      const otherIds = store.cards.map((c) => c.id).filter((id) => id !== TARGET_ID);
      check(`阶段${phaseKey} 非目标卡片数量=${cfg.count - 1}`, otherIds.length === cfg.count - 1,
        `实际 ${otherIds.length}`);

      // 2) 拍摄“其余卡片”的身份 + 位置基线（测量窗口从此刻开始）。
      const baseline = new Map();
      for (const id of otherIds) {
        const root = cardRoot(id);
        baseline.set(id, { root, index: childIndex(root), uid: root?.dataset.instanceUid ?? null });
      }
      const eventBufferStart = rootEvents.length;
      const appMonitorStart = studio.monitor.events.length;

      const stepRecords = [];
      const disturbances = {
        rootRemovedOther: 0,
        rootAddedOther: 0,
        referenceChanged: 0,
        disconnectedOrDetached: 0,
        indexChanged: 0,
        targetRootReplaced: 0,
      };
      let exportMismatches = 0;
      let leakHits = 0;
      let formatChecks = 0;
      let domOrderMismatches = 0;
      let visualOrderMismatches = 0;
      let bodyLeakHits = 0;

      const targetRootBefore = cardRoot(TARGET_ID);

      for (let step = 1; step <= TOGGLES_PER_PHASE; step += 1) {
        const stepStart = performance.now();
        const targetRoot = cardRoot(TARGET_ID);
        const toggleBtn = targetRoot?.querySelector('button[data-action="toggle-title"]');
        if (!toggleBtn) throw new Error(`步骤 ${step}：找不到目标卡片的标题切换按钮`);

        // 真实点击（事件经过列表上的委托监听器 → Store → 同步渲染 → 导出重算）。
        toggleBtn.click();
        await sleepTick(); // 刷新 MutationObserver 回调

        const card = store.getCard(TARGET_ID);
        const expectDistributed = card.title != null; // 奇数次加、偶数次移（起始为省略）
        const expectedTitle = expectDistributed ? card.title : card.fallbackTitle;
        const expectedTag = expectDistributed ? '分发标题' : '后备标题（标题省略）';
        const expectedBtnLabel = expectDistributed ? '移去标题' : '加上标题';

        // —— 断言 A：导出面板“立即”反映当前内容（同一同步链路，点击后已重算）——
        const visibleText = outputEl.textContent;
        const storeText = store.exportText();
        let stepOk = true;
        const problems = [];

        if (visibleText !== storeText) {
          stepOk = false; problems.push('导出面板文本与 store.exportText() 不一致（非即时/被缓存）');
        }
        const block = extractCardBlock(visibleText, TARGET_ID);
        if (!block) {
          stepOk = false; problems.push('导出文本中找不到目标卡片块');
        } else {
          const titleLineExpected = `标题（${expectedTag}）：${expectedTitle}`;
          if (!block.includes(titleLineExpected)) {
            stepOk = false;
            problems.push(`标题行不符：期望包含「${titleLineExpected}」`);
          }
          // 插槽按画面顺序出现
          const markers = orderMarkers(store.slotOrder);
          const positions = markers.map((m) => block.indexOf(m));
          if (positions.some((p) => p < 0) || !(positions[0] < positions[1])) {
            stepOk = false;
            problems.push(`插槽顺序不符：marker 位置=${JSON.stringify(positions)}，顺序=${store.slotOrder.join('+')}`);
          }
        }
        if (toggleBtn.textContent !== expectedBtnLabel) {
          stepOk = false; problems.push(`按钮文案应为「${expectedBtnLabel}」，实际「${toggleBtn.textContent}」`);
        }
        if (targetRoot.dataset.titleState !== (expectDistributed ? 'distributed' : 'fallback')) {
          stepOk = false; problems.push('卡片 titleState 标记错误');
        }

        // —— 断言 B：JSON 导出同样即时且为白名单投影；第 1/16/32 步额外切换真实 JSON 标签页 ——
        const jsonText = store.exportJSON();
        let parsed;
        try {
          parsed = JSON.parse(jsonText);
        } catch (err) {
          stepOk = false; problems.push(`JSON 无法解析：${err.message}`);
        }
        if (parsed) {
          const pub = parsed.cards.find((c) => c.id === TARGET_ID);
          if (!pub || pub.title !== expectedTitle || pub.titleSource !== (expectDistributed ? 'distributed' : 'fallback')) {
            stepOk = false; problems.push(`JSON 目标标题投影错误：${JSON.stringify(pub?.title)} / ${pub?.titleSource}`);
          }
          const jsonOrder = pub.slots.map((s) => s.kind).join('+');
          if (jsonOrder !== store.slotOrder.join('+')) {
            stepOk = false; problems.push(`JSON 插槽顺序 ${jsonOrder} != ${store.slotOrder.join('+')}`);
          }
          const forbidden = findForbiddenKeys(parsed);
          if (forbidden.length > 0) {
            stepOk = false; problems.push(`JSON 投影出现内部键：${forbidden.join(', ')}`);
          }
          if (step === 1 || step === 16 || step === 32) {
            const jsonTab = doc.querySelector('.tab[data-format="json"]');
            jsonTab.click();
            await sleepTick();
            const panelJson = outputEl.textContent;
            try {
              JSON.parse(panelJson);
              if (panelJson !== store.exportJSON()) {
                stepOk = false; problems.push('JSON 标签页面板内容与导出函数不一致');
              }
              formatChecks += 1;
            } catch {
              stepOk = false; problems.push('JSON 标签页输出不是合法 JSON');
            }
            doc.querySelector('.tab[data-format="text"]').click();
            await sleepTick();
          }
        }

        // —— 断言 C：草稿零泄漏（文本面板 + JSON + 整个 iframe 页面可见文本）——
        const leaksText = findDraftLeaks(visibleText, store.cards);
        const leaksJson = findDraftLeaks(jsonText, store.cards);
        leakHits += leaksText.length + leaksJson.length;
        if (leaksText.length || leaksJson.length) {
          stepOk = false;
          problems.push(`草稿泄漏：文本 ${leaksText.length} 处 / JSON ${leaksJson.length} 处`);
        }
        const bodyText = doc.body.innerText || '';
        const bodyLeaks = findDraftLeaks(bodyText, store.cards);
        bodyLeakHits += bodyLeaks.length;
        if (bodyLeaks.length) {
          stepOk = false; problems.push(`iframe 页面文本中出现草稿 ${bodyLeaks.length} 处`);
        }

        // —— 断言 D：其余卡片身份/位置/连接状态逐拍比对 ——
        for (const id of otherIds) {
          const before = baseline.get(id);
          const now = cardRoot(id);
          if (now !== before.root) disturbances.referenceChanged += 1;
          if (!now || !now.isConnected || now.parentElement !== listEl) {
            disturbances.disconnectedOrDetached += 1;
          }
          if (now && childIndex(now) !== before.index) {
            disturbances.indexChanged += 1;
          }
          if (now?.dataset.instanceUid && before.uid && now.dataset.instanceUid !== before.uid) {
            disturbances.referenceChanged += 1;
          }
        }
        if (cardRoot(TARGET_ID) !== targetRootBefore) disturbances.targetRootReplaced += 1;

        // —— 断言 E：DOM 插槽顺序与画面几何顺序一致 ——
        const domOrder = studio.renderer.getSlotDomOrder(TARGET_ID);
        if (domOrder?.join('+') !== store.slotOrder.join('+')) {
          domOrderMismatches += 1;
          stepOk = false; problems.push(`目标卡 DOM 插槽顺序 ${domOrder?.join('+')}`);
        }
        const track = targetRoot.querySelector('[data-role="slot-track"]');
        const slotNodes = [...track.children];
        const tops = slotNodes.map((n) => n.getBoundingClientRect().top);
        if (!(tops[0] < tops[1])) {
          visualOrderMismatches += 1;
          stepOk = false; problems.push(`画面几何顺序不符：tops=${JSON.stringify(tops)}`);
        }

        const stepMs = performance.now() - stepStart;
        timings.maxStepMs = Math.max(timings.maxStepMs, stepMs);
        stepRecords.push({
          step,
          action: expectDistributed ? 'add-title' : 'remove-title',
          titleSource: expectDistributed ? 'distributed' : 'fallback',
          expectedTitle,
          pass: stepOk,
          problems,
          stepMs: Number(stepMs.toFixed(2)),
        });
        if (!stepOk) {
          exportMismatches += 1;
          log(`  步骤 ${String(step).padStart(2, '0')} ${expectDistributed ? '加上' : '移去'}标题：FAIL ${problems.join('；')}`);
        }
      }

      // —— 窗口内独立观测器的卡片根事件统计（只看“其余卡片”）——
      const windowEvents = rootEvents.slice(eventBufferStart);
      for (const evt of windowEvents) {
        if (evt.id === TARGET_ID) continue;
        if (evt.type === 'removed') disturbances.rootRemovedOther += 1;
        if (evt.type === 'added') disturbances.rootAddedOther += 1;
      }
      const appEventsInWindow = studio.monitor.events.slice(appMonitorStart)
        .filter((e) => e.cardId !== TARGET_ID);

      const totalDisturbance =
        disturbances.rootRemovedOther +
        disturbances.rootAddedOther +
        disturbances.referenceChanged +
        disturbances.disconnectedOrDetached +
        disturbances.indexChanged;

      phases[phaseKey] = {
        count: cfg.count,
        slotOrder: cfg.order,
        toggles: TOGGLES_PER_PHASE,
        steps: stepRecords,
        exportMismatches,
        leakHits,
        bodyLeakHits,
        formatChecks,
        domOrderMismatches,
        visualOrderMismatches,
        disturbances,
        independentRootEventsInWindow: windowEvents,
        appMonitorEventsInWindow: appEventsInWindow,
        totalOtherCardDisturbances: totalDisturbance,
        phaseMs: Number((performance.now() - phaseStarted).toFixed(1)),
        otherCardCount: otherIds.length,
      };
      timings[phaseKey] = phases[phaseKey].phaseMs;

      check(`阶段${phaseKey} 32 次操作后导出均立即反映当前内容（标题/顺序/面板一致性）`,
        exportMismatches === 0, `${TOGGLES_PER_PHASE - exportMismatches}/32 步通过`);
      check(`阶段${phaseKey} 每次导出（文本+JSON+页面文本）草稿零命中`,
        leakHits === 0 && bodyLeakHits === 0,
        `导出命中 ${leakHits}，页面文本命中 ${bodyLeakHits}`);
      check(`阶段${phaseKey} 其余 ${otherIds.length} 张卡片“移出再插入/替换/移位”次数为 0`,
        totalDisturbance === 0,
        JSON.stringify(disturbances));
      check(`阶段${phaseKey} 独立 MutationObserver 未记录其余卡片根节点移除/新增`,
        disturbances.rootRemovedOther === 0 && disturbances.rootAddedOther === 0,
        `removed=${disturbances.rootRemovedOther}, added=${disturbances.rootAddedOther}`);
      check(`阶段${phaseKey} 插槽 DOM 顺序与画面几何顺序均等于设定顺序`,
        domOrderMismatches === 0 && visualOrderMismatches === 0,
        `domMismatch=${domOrderMismatches}, visualMismatch=${visualOrderMismatches}`);
      check(`阶段${phaseKey} JSON 标签页输出为合法且最新的 JSON（抽查 3 步）`,
        formatChecks === 3, `实际抽查 ${formatChecks} 步`);
      log(`阶段 ${phaseKey} 完成：导出不符 ${exportMismatches}/32；扰动总数 ${totalDisturbance}；耗时 ${phases[phaseKey].phaseMs}ms`);
      return phases[phaseKey];
    }

    // —— 阶段 A：32 个，具名 → 无名，32 次切换 ——
    await runPhase('A', { count: COUNT_A, order: ORDER_NAMED_FIRST });

    // —— 阶段 B：增至 45、交换顺序（无名 → 具名），再 32 次 ——
    await runPhase('B', { count: COUNT_B, order: ORDER_DEFAULT_FIRST });

    // 预览全程保持打开：iframe 仍连接在父文档中，且列表仍在。
    const previewStillOpen = frame.isConnected
      && frame.contentDocument?.getElementById('previewList')?.isConnected
      && frame.contentDocument.querySelectorAll('.share-card').length === COUNT_B;
    check('预览 iframe 全程保持打开、未导航/关闭，最终仍有 45 张卡片', previewStillOpen);

    const overallPass = checks.every((c) => c.pass)
      && phases.A.exportMismatches === 0
      && phases.B.exportMismatches === 0
      && phases.A.totalOtherCardDisturbances === 0
      && phases.B.totalOtherCardDisturbances === 0;

    const result = {
      task: '分享组件公开副本：32 次标题切换稳定性 + 45 组件换序复测',
      generatedAt: new Date().toISOString(),
      userAgent: navigator.userAgent,
      url: location.href,
      targetId: TARGET_ID,
      overallPass,
      summary: {
        phaseA: {
          count: phases.A.count,
          toggles: phases.A.toggles,
          exportStepsPassed: TOGGLES_PER_PHASE - phases.A.exportMismatches,
          otherCards: phases.A.otherCardCount,
          otherCardDisturbances: phases.A.totalOtherCardDisturbances,
          leakHits: phases.A.leakHits + phases.A.bodyLeakHits,
          phaseMs: phases.A.phaseMs,
        },
        phaseB: {
          count: phases.B.count,
          slotOrder: phases.B.slotOrder,
          toggles: phases.B.toggles,
          exportStepsPassed: TOGGLES_PER_PHASE - phases.B.exportMismatches,
          otherCards: phases.B.otherCardCount,
          otherCardDisturbances: phases.B.totalOtherCardDisturbances,
          leakHits: phases.B.leakHits + phases.B.bodyLeakHits,
          phaseMs: phases.B.phaseMs,
        },
        maxStepMs: timings.maxStepMs,
        checksTotal: checks.length,
        checksPassed: checks.filter((c) => c.pass).length,
      },
      checks,
      phases,
    };

    window.__VERIFY_RESULT__ = result;
    document.documentElement.dataset.verify = overallPass ? 'pass' : 'fail';
    verdictEl.className = `verdict show ${overallPass ? 'pass' : 'fail'}`;
    verdictEl.dataset.verdict = overallPass ? 'pass' : 'fail';
    verdictEl.textContent = overallPass
      ? `核验结论：PASS ✅  阶段A 32/32 导出即时正确，其余 31 张扰动 0；阶段B 45 组件换序后 32/32 正确，其余 44 张扰动 0；草稿泄漏 0。`
      : `核验结论：FAIL ❌  请查看下方报告中的 FAIL 条目与步骤明细。`;
    runStateEl.textContent = overallPass ? '全部断言通过' : '存在失败断言';

    logLines.push('', '===== 结构化核验结果 =====', JSON.stringify(result, null, 2));
    reportEl.textContent = logLines.join('\n');
    log('核验结束。');
    return result;
  } catch (err) {
    fatal = err;
    const message = err?.stack ? err.stack : String(err);
    logLines.push(`\nFATAL 核验脚本异常：${message}`);
    reportEl.textContent = logLines.join('\n');
    window.__VERIFY_RESULT__ = { overallPass: false, fatal: String(err), stack: err?.stack ?? null };
    document.documentElement.dataset.verify = 'fail';
    verdictEl.className = 'verdict show fail';
    verdictEl.dataset.verdict = 'fail';
    verdictEl.textContent = `核验脚本异常：${err?.message ?? err}`;
    runStateEl.textContent = '核验脚本异常';
    check('核验脚本正常完成', false, String(err?.message ?? err));
    return window.__VERIFY_RESULT__;
  } finally {
    observer?.disconnect();
    runBtn.disabled = false;
    running = false;
  }
}

runBtn.addEventListener('click', () => { void runVerification(); });

// 页面加载后自动运行一次（headless --dump-dom + virtual-time 可直接取结论）。
window.addEventListener('load', () => {
  setTimeout(() => { void runVerification(); }, 300);
});
