/**
 * app.js — 浏览器入口控制器：把核心引擎、DOM 呈现与页面交互组装起来。
 *
 * 打开 index.html 即得到完整实验台：
 *  - 8 个确定性合成场景按钮（含题面主场景与全部边界/性能场景）；
 *  - 真实 Pointer Events 拖动（鼠标/触摸），记录逐条进入 CrossingDetector，
 *    标记位置经 requestAnimationFrame 按刷新窗口合并写入；
 *  - 同一输入并行跑“旧实现”（每条记录直写幽灵标记），计数 96 vs 3 可直接核对；
 *  - 右侧实时统计、有序经过序列、命中状态与事件日志。
 *
 * 也导出 createDragApp 供 browser/browser-tests.js 在真实 Chrome 中做端到端断言。
 */

import {
  CoalescedDragTracker,
  NaiveDragTracker,
  waitForFrames,
  wait,
} from './drag-core.js';
import { createTrackGeometry } from './drag-core.js';
import { createStageView, clientYToContentY } from './render.js';
import { SCENARIO_MENU, SCENARIO_BUILDERS } from './scenarios.js';

const LOG_LIMIT = 300;

function escapeHtml(value) {
  return String(value)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

/**
 * 在 root 元素内创建实验台。
 * @param {HTMLElement} root
 * @param {object} [options]
 * @param {number} [options.pacing=260] 脚本场景每个刷新窗口之间的节奏 ms（测试传 0）
 * @param {() => number} [options.raf] 帧调度（默认 requestAnimationFrame）
 * @param {boolean} [options.exposeGlobal=true] 是否挂到 window.__DRAG_LAB__
 */
export function createDragApp(root, options = {}) {
  const pacing = options.pacing ?? 260;
  const raf = options.raf ?? ((cb) => requestAnimationFrame(cb));
  const geometry = options.geometry ?? createTrackGeometry();

  root.innerHTML = `
    <div class="lab">
      <header class="lab-header">
        <h1>拖动标记经过 32 个高度不同的目标</h1>
        <p class="subtitle">
          题面实现：单次屏幕刷新前会收到多条移动记录 —— <strong>每一条记录都保留经过的目标编号与顺序</strong>，
          屏上每个刷新窗口只呈现<strong>最后一次落点</strong>；跨过缝隙返回<strong>无命中</strong>。
        </p>
        <div class="invariant-bar" aria-label="实现不变量">
          <span class="inv-chip">① 记录判定：96 条一条不丢</span>
          <span class="inv-chip">② 位置写入：3 个窗口 ≤ 3 次</span>
          <span class="inv-chip">③ 缝隙命中：null（无命中）</span>
          <span class="inv-chip inv-bad">旧实现直写：96 次</span>
        </div>
      </header>

      <main class="lab-grid">
        <section class="card stage-card" aria-label="目标轨道">
          <div class="card-head">
            <h2>目标轨道 <span class="muted">32 个目标 · 高度两两不同（20–82px）· 目标间为缝隙</span></h2>
          </div>
          <div data-role="stage"></div>
        </section>

        <aside class="side-col">
          <section class="card controls-card" aria-label="场景控制">
            <h2>合成场景输入</h2>
            <div class="btn-grid">
              ${SCENARIO_MENU.map(
                (item) => `
                <button type="button" class="btn ${item.primary ? 'btn-primary' : ''}"
                        data-action="${item.action}">${escapeHtml(item.label)}</button>`,
              ).join('')}
              <button type="button" class="btn btn-ghost" data-action="reset">重置实验台</button>
            </div>
            <label class="check-row">
              <input type="checkbox" data-role="naive-toggle" checked />
              显示旧实现“每条记录直写”的幽灵标记（对照计数始终保留）
            </label>
          </section>

          <section class="card stats-card" aria-label="核验计数">
            <h2>实时核验计数</h2>
            <div class="stat-grid">
              <div class="stat">
                <span class="stat-label">移动记录总数</span>
                <strong data-testid="stat-records">0</strong>
              </div>
              <div class="stat stat-good">
                <span class="stat-label">合并后位置写入（上限=窗口数）</span>
                <strong data-testid="stat-writes">0</strong>
              </div>
              <div class="stat stat-bad">
                <span class="stat-label">旧实现位置直写次数</span>
                <strong data-testid="stat-naive">0</strong>
              </div>
              <div class="stat">
                <span class="stat-label">已刷新窗口 / flush 次数</span>
                <strong data-testid="stat-frames">0</strong>
              </div>
              <div class="stat">
                <span class="stat-label">保留的经过次数（含重复）</span>
                <strong data-testid="stat-passes">0</strong>
              </div>
              <div class="stat stat-hit">
                <span class="stat-label">当前命中（最后落点）</span>
                <strong data-testid="stat-hit" class="hit-text">无命中</strong>
              </div>
            </div>
            <div class="verdict" data-testid="verdict" role="status">尚未运行场景：可点击上方按钮，或直接拖动左侧标记。</div>
          </section>

          <section class="card sequence-card" aria-label="经过目标顺序">
            <h2>经过目标编号与顺序 <span class="muted" data-testid="sequence-count">0 次</span></h2>
            <ol class="sequence" data-testid="sequence" aria-live="polite"></ol>
          </section>

          <section class="card log-card" aria-label="事件日志">
            <h2>事件日志</h2>
            <div class="event-log" data-testid="event-log" aria-live="polite"></div>
          </section>
        </aside>
      </main>

      <footer class="lab-footer">
        本地核验：<code>npm start</code> 后访问 <code>http://127.0.0.1:8123</code>；
        自动化：<code>npm test</code>（Node 断言）与 <code>npm run test:browser</code>（真实 Chrome CDP）。
        全部输入为确定性合成数据，仅访问 localhost。
      </footer>
    </div>
  `;

  const stageHost = root.querySelector('[data-role="stage"]');
  const view = createStageView(stageHost, geometry);

  const els = {
    records: root.querySelector('[data-testid="stat-records"]'),
    writes: root.querySelector('[data-testid="stat-writes"]'),
    naive: root.querySelector('[data-testid="stat-naive"]'),
    frames: root.querySelector('[data-testid="stat-frames"]'),
    passes: root.querySelector('[data-testid="stat-passes"]'),
    hit: root.querySelector('[data-testid="stat-hit"]'),
    verdict: root.querySelector('[data-testid="verdict"]'),
    sequence: root.querySelector('[data-testid="sequence"]'),
    sequenceCount: root.querySelector('[data-testid="sequence-count"]'),
    log: root.querySelector('[data-testid="event-log"]'),
    naiveToggle: root.querySelector('[data-role="naive-toggle"]'),
    buttons: [...root.querySelectorAll('button[data-action]')],
  };

  /** @type {{fixed:CoalescedDragTracker,naive:NaiveDragTracker,scenario:object|null}|null} */
  let session = null;
  let busy = false;
  let lastReport = null;
  let destroyed = false;

  function nowStamp() {
    const d = new Date();
    return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}:${String(
      d.getSeconds(),
    ).padStart(2, '0')}.${String(d.getMilliseconds()).padStart(3, '0')}`;
  }

  function log(message, kind = 'info') {
    const row = document.createElement('div');
    row.className = `log-row log-${kind}`;
    row.innerHTML = `<span class="log-time">${nowStamp()}</span><span class="log-msg">${escapeHtml(message)}</span>`;
    els.log.appendChild(row);
    while (els.log.childElementCount > LOG_LIMIT) {
      els.log.firstElementChild.remove();
    }
    els.log.scrollTop = els.log.scrollHeight;
  }

  function syncStats() {
    if (!session) return;
    const { fixed, naive } = session;
    els.records.textContent = String(fixed.recordsReceived);
    els.writes.textContent = String(fixed.writeCount);
    els.naive.textContent = String(naive.writeCount);
    els.frames.textContent = String(fixed.frameCount);
    els.passes.textContent = String(fixed.crossings.length);
    els.sequenceCount.textContent = `${fixed.crossings.length} 次`;
    const hitId = fixed.hitId;
    if (hitId) {
      const target = geometry.targets.find((t) => t.id === hitId);
      els.hit.textContent = `${hitId}（高 ${target?.height ?? '?'}px）`;
      els.hit.classList.add('hit-target');
      els.hit.classList.remove('hit-none');
    } else {
      els.hit.textContent = '无命中（缝隙/轨道外）';
      els.hit.classList.add('hit-none');
      els.hit.classList.remove('hit-target');
    }
  }

  function appendSequenceChip(pass) {
    const li = document.createElement('li');
    li.className = 'seq-chip';
    li.dataset.targetId = pass.targetId;
    li.dataset.seq = String(pass.seq);
    li.title = `第 ${pass.seq} 次经过 ${pass.targetId}（目标高度 ${pass.height}px${
      pass.window != null ? `，窗口 ${pass.window + 1}` : ''
    }）`;
    li.textContent = pass.targetId;
    els.sequence.appendChild(li);
  }

  function setVerdict(text, kind = 'info') {
    els.verdict.textContent = text;
    els.verdict.className = `verdict verdict-${kind}`;
  }

  /** 用给定场景（或空会话）重建两条管线；视觉与列表同步清空。 */
  function createSession(scenario = null) {
    view.resetVisuals();
    els.sequence.innerHTML = '';
    els.log.innerHTML = '';
    lastReport = null;

    // 空会话初始标记放在顶部 padding 内 y=12（T01 顶边在 y=24），
    // 既保持“轨道上方无命中”，又避免标记芯片在 y=0 被视口裁切。
    const start = scenario?.start ?? { x: geometry.width / 2, y: 12 };
    view.placeMarkerAt(start.y);

    const fixed = new CoalescedDragTracker({
      targets: geometry.targets,
      start,
      scheduleFrame: (cb) => raf(cb),
      writePosition: (position, info) => {
        view.writeMarker(position);
        view.scrollToFollow(position.y);
        view.addLandingPin(position, `落点${info.frame}`);
        syncStats();
        log(
          `刷新窗口 #${info.frame}：合并写入标记位置 → 最后落点 y=${position.y.toFixed(1)}px（本窗累计记录 ${info.recordSeq} 条）`,
          'flush',
        );
      },
      onPass: (pass) => {
        view.markTargetPassed(pass.targetId, pass.seq);
        appendSequenceChip(pass);
        syncStats();
        log(
          `保留经过：${pass.targetId}（高度 ${pass.height}px）· 顺序第 ${pass.seq}${
            pass.window != null ? ` · 到达于窗口 ${pass.window + 1}` : ''
          }`,
          'pass',
        );
      },
      onHitChange: (change) => {
        view.setActiveTarget(change.to);
        syncStats();
        if (change.to) {
          const target = geometry.targets.find((t) => t.id === change.to);
          log(`命中目标 ${change.to}（高度 ${target?.height ?? '?'}px）`, 'hit');
        } else {
          log('指针位于缝隙/轨道外：命中测试返回 null —— 无命中', 'gap');
        }
      },
    });

    const naive = new NaiveDragTracker({
      targets: geometry.targets,
      start,
      writePosition: (position) => {
        view.writeGhost(position);
        syncStats();
      },
    });

    session = { fixed, naive, scenario };
    syncStats();
    return session;
  }

  function resetLab() {
    if (busy) return;
    createSession(null);
    setVerdict('已重置：可点击场景按钮，或直接拖动左侧标记（记录逐条保留、写入按帧合并）。', 'info');
    log('实验台已重置', 'system');
  }

  /** 对照 expect 计算真实结果，返回报告对象（不编造，全部来自运行计数）。 */
  function evaluate(scenario, sess) {
    const { fixed, naive } = sess;
    const actualIds = fixed.crossings.map((p) => p.targetId);
    const expectedIds = scenario.expect?.crossingIds ?? null;
    const checks = [];
    const add = (name, ok, detail) => checks.push({ name, ok: !!ok, detail });

    add('移动记录总数', fixed.recordsReceived === scenario.expect?.totalRecords,
      `实际 ${fixed.recordsReceived} / 期望 ${scenario.expect?.totalRecords}`);
    add('刷新窗口数', fixed.frameCount === scenario.expect?.windows,
      `实际 flush ${fixed.frameCount} / 期望 ${scenario.expect?.windows}`);
    add('合并后位置写入 ≤ 窗口数', fixed.writeCount <= scenario.expect?.windows,
      `实际写入 ${fixed.writeCount} / 窗口 ${scenario.expect?.windows}`);
    add('合并后写入数恰为每窗一次', fixed.writeCount === scenario.expect?.fixedWrites,
      `实际 ${fixed.writeCount} / 期望 ${scenario.expect?.fixedWrites}`);
    add('旧实现逐记录直写数', naive.writeCount === scenario.expect?.naiveWrites,
      `实际 ${naive.writeCount} / 期望 ${scenario.expect?.naiveWrites}`);
    if (expectedIds) {
      const same = actualIds.length === expectedIds.length && actualIds.every((id, i) => id === expectedIds[i]);
      add('经过目标编号与顺序完整', same,
        `实际序列 [${actualIds.join(', ')}]${same ? '' : `；期望 [${expectedIds.join(', ')}]`}`);
    }
    if (scenario.expect?.finalHitId !== undefined) {
      add('最终落点命中', fixed.hitId === scenario.expect.finalHitId,
        `实际 ${fixed.hitId ?? 'null(无命中)'} / 期望 ${scenario.expect.finalHitId ?? 'null'}`);
    }
    // 两条管线使用同一判定器语义，经过序列必须一致（合并没有丢任何目标）。
    const naiveIds = naive.crossings.map((p) => p.targetId);
    add('合并管线与旧管线经过序列一致',
      JSON.stringify(naiveIds) === JSON.stringify(actualIds),
      `合并 ${actualIds.length} 次 / 旧实现 ${naiveIds.length} 次`);

    const ok = checks.every((c) => c.ok);
    return { id: scenario.id, label: scenario.label, ok, checks,
      counts: {
        records: fixed.recordsReceived,
        fixedWrites: fixed.writeCount,
        naiveWrites: naive.writeCount,
        frames: fixed.frameCount,
        passes: actualIds.length,
        hitId: fixed.hitId,
        sequence: actualIds,
      } };
  }

  async function runScenario(key) {
    if (busy || destroyed) return null;
    const builder = SCENARIO_BUILDERS[key];
    if (!builder) return null;
    busy = true;
    els.buttons.forEach((b) => {
      b.disabled = true;
    });
    try {
      const scenario = builder(geometry);
      const sess = createSession(scenario);
      setVerdict(`正在运行：${scenario.label} …`, 'run');
      log(`开始场景「${scenario.label}」：${scenario.windows.length} 个刷新窗口`, 'system');

      for (let w = 0; w < scenario.windows.length; w += 1) {
        const records = scenario.windows[w];
        // 一个窗口内的多条记录在同一个同步任务中全部到达：
        // 每条都进入判定器；固定管线只安排一个 rAF flush。
        for (const record of records) {
          sess.fixed.record(record, { window: w });
          sess.naive.record(record, { window: w });
        }
        // 等待本窗口的 rAF 回调执行（flush 在我们注册的等待回调之前注册）。
        await waitForFrames(2);
        if (pacing > 0 && w < scenario.windows.length - 1) await wait(pacing);
      }

      const report = evaluate(scenario, sess);
      lastReport = report;
      const writeBoundOk = report.counts.fixedWrites <= scenario.windows.length;
      if (report.ok) {
        setVerdict(
          `✓ 通过：${report.counts.records} 条记录全部处理；合并写入 ${report.counts.fixedWrites} 次（≤ ${scenario.windows.length} 窗口），` +
            `旧实现直写 ${report.counts.naiveWrites} 次；完整保留 ${report.counts.passes} 次经过顺序。`,
          'pass',
        );
        log(`场景通过：写入 ${report.counts.fixedWrites} vs 旧实现 ${report.counts.naiveWrites}，经过 ${report.counts.passes} 次`, 'system');
      } else {
        const failed = report.checks.filter((c) => !c.ok).map((c) => c.name);
        setVerdict(`✗ 断言未通过：${failed.join('；')}（详见事件日志/测试报告）`, 'fail');
        log(`场景存在失败断言：${failed.join('；')}`, 'error');
      }
      if (!writeBoundOk) {
        setVerdict(`✗ 违反写入上限：${report.counts.fixedWrites} > ${scenario.windows.length}`, 'fail');
      }
      return report;
    } catch (err) {
      console.error('[drag-lab] scenario failed', err);
      setVerdict(`运行出错：${err?.message ?? err}`, 'fail');
      log(`运行出错：${err?.message ?? err}`, 'error');
      return { ok: false, error: String(err) };
    } finally {
      busy = false;
      els.buttons.forEach((b) => {
        b.disabled = false;
      });
    }
  }

  // ---- 真实 Pointer Events 拖动（鼠标 / 触摸 / 笔） ----
  let pointerId = null;
  const onPointerDown = (event) => {
    if (event.pointerType === 'mouse' && event.button !== 0) return;
    if (busy) return; // 脚本回放期间不插入手动输入
    if (!session) createSession(null);
    event.preventDefault();
    try {
      view.viewport.setPointerCapture(event.pointerId);
    } catch {
      /* 合成事件或某些环境下指针未激活时忽略 */
    }
    pointerId = event.pointerId;
    const y = clampY(clientYToContentY(view.content, event.clientY));
    session.fixed.record({ x: geometry.width / 2, y }, { source: 'pointer' });
    syncStats();
  };

  const onPointerMove = (event) => {
    if (pointerId === null || event.pointerId !== pointerId) return;
    const y = clampY(clientYToContentY(view.content, event.clientY));
    session.fixed.record({ x: geometry.width / 2, y }, { source: 'pointer' });
  };

  const endPointer = (event) => {
    if (pointerId === null || event.pointerId !== pointerId) return;
    pointerId = null;
    try {
      view.viewport.releasePointerCapture(event.pointerId);
    } catch {
      /* ignore */
    }
  };

  function clampY(y) {
    if (!Number.isFinite(y)) return 0;
    return Math.max(0, Math.min(geometry.contentHeight, y));
  }

  view.viewport.addEventListener('pointerdown', onPointerDown);
  view.viewport.addEventListener('pointermove', onPointerMove);
  view.viewport.addEventListener('pointerup', endPointer);
  view.viewport.addEventListener('pointercancel', endPointer);

  els.naiveToggle.addEventListener('change', () => {
    view.ghost.style.display = els.naiveToggle.checked ? '' : 'none';
  });
  view.ghost.style.display = els.naiveToggle.checked ? '' : 'none';

  root.addEventListener('click', (event) => {
    const button = event.target.closest('button[data-action]');
    if (!button || !root.contains(button)) return;
    const action = button.dataset.action;
    if (action === 'reset') resetLab();
    else void runScenario(action);
  });

  // 初始空会话（标记位于 y=0，命中为无命中）。
  createSession(null);
  log('实验台就绪：核心引擎与真实 rAF 合并写入已挂载。', 'system');

  const controller = {
    geometry,
    view,
    runScenario,
    reset: resetLab,
    get busy() {
      return busy;
    },
    get report() {
      return lastReport;
    },
    get state() {
      if (!session) return null;
      return {
        records: session.fixed.recordsReceived,
        fixedWrites: session.fixed.writeCount,
        naiveWrites: session.naive.writeCount,
        frames: session.fixed.frameCount,
        passes: session.fixed.crossings.map((p) => p.targetId),
        hitId: session.fixed.hitId,
      };
    },
    /** 供浏览器测试直接派发合成 PointerEvent 时使用的坐标换算。 */
    clientYForContentY(y) {
      return view.content.getBoundingClientRect().top + y;
    },
    destroy() {
      destroyed = true;
      view.viewport.removeEventListener('pointerdown', onPointerDown);
      view.viewport.removeEventListener('pointermove', onPointerMove);
      view.viewport.removeEventListener('pointerup', endPointer);
      view.viewport.removeEventListener('pointercancel', endPointer);
    },
  };

  if (options.exposeGlobal !== false && typeof window !== 'undefined') {
    window.__DRAG_LAB__ = controller;
  }
  return controller;
}

// 直接作为 index.html 的入口模块时，挂载到 <div id="app">。
// 被 browser-tests.js 导入时页面没有 #app，不会自动挂载（测试自行创建夹具）。
if (typeof document !== 'undefined') {
  const autoRoot = document.getElementById('app');
  if (autoRoot) {
    createDragApp(autoRoot);
  }
}
