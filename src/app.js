/**
 * src/app.js
 * 浏览器入口应用：把纯逻辑脚本、KeyedCandidateList（或缺陷对照的
 * RebuildCandidateList）、CompositionInput、InsertionMeter 与页面控件接线。
 *
 * 页面同时暴露 window.__IME_SCENARIO__ 供浏览器自动化测试与人工核验调用。
 */

import {
  POOL_SIZE,
  REPLAY_ROUNDS_SHORT,
  REPLAY_ROUNDS_LONG,
  DEFAULT_SEED,
  createCandidatePool,
  buildReplayScript,
  businessId,
  selectionSignature,
} from './model.js';
import { KeyedCandidateList } from './candidate-list.js';
import { RebuildCandidateList } from './rebuild-list.js';
import { CompositionInput } from './composition.js';
import { InsertionMeter } from './metrics.js';
import { ScenarioEngine } from './engine.js';
import { checkRoundState } from './verify.js';
import { bindCandidateKeyboard } from './keyboard.js';

const MODE = document.documentElement.dataset.mode === 'rebuild' ? 'rebuild' : 'keyed';

const MODE_TEXT = MODE === 'rebuild'
  ? '缺陷复现：每轮整表重建（预期 32×32=1024 次插入）'
  : '正确实现：业务编号 keyed 节点复用 + 最小移动（每轮 ≤1 次插入）';

function el(selector) {
  return document.querySelector(selector);
}

function renderShell(root) {
  root.innerHTML = `
    <div class="page">
      <header class="page-header">
        <h1>
          输入法组合期 · 候选词列表轮换回放
          <span class="mode-badge ${MODE}">${MODE === 'rebuild' ? '缺陷复现页' : '正确实现页'}</span>
        </h1>
        <p class="subtitle">
          合成输入与本地确定性脚本：连续 ${REPLAY_ROUNDS_SHORT} 轮 / ${REPLAY_ROUNDS_LONG} 轮回放中，
          每轮仅一个候选按 move-to-front 移到队首；焦点按业务编号延续，
          节点身份、选区方向/起止与未提交文本全程保持，列表呈现最新顺序。
        </p>
        <p class="top-links">
          ${MODE === 'keyed'
            ? '<a href="./buggy.html">对照：缺陷复现页（整表重建）</a>'
            : '<a href="./index.html">返回：正确实现页</a>'}
          <a href="./tests/browser/run.html" target="_blank" rel="noreferrer">浏览器自动化测试页</a>
          <a href="./README.md" target="_blank" rel="noreferrer">运行与核验说明 README</a>
        </p>
      </header>

      <div class="layout">
        <div>
          <section class="panel" aria-label="回放控制与组合输入">
            <h2>回放控制 <span class="count">合成脚本 seed=${DEFAULT_SEED} · 候选 ${POOL_SIZE} 个业务编号</span></h2>
            <div class="controls">
              <button class="btn primary" type="button" data-action="play-32">▶ 播放 32 轮</button>
              <button class="btn primary" type="button" data-action="play-45">▶ 播放 45 轮</button>
              <button class="btn" type="button" data-action="step">单步一轮</button>
              <button class="btn ghost" type="button" data-action="reset">重置</button>
              <button class="btn" type="button" data-action="selfcheck">运行内建核验（32 轮同步）</button>
              <label class="option-row"><input type="checkbox" data-control="paced" checked> 逐轮节奏播放</label>
            </div>
            <p class="status-line" data-role="status">就绪：点击“播放 32 轮”，或使用 <code>window.__IME_SCENARIO__.play(32)</code>。</p>

            <div class="composition-box">
              <label class="field-label" for="composition-input">未提交文本（IME composition，焦点始终留在本输入框）</label>
              <input id="composition-input" type="text" autocomplete="off" autocapitalize="off"
                autocorrect="off" spellcheck="false"
                aria-label="输入法组合输入框" aria-describedby="selection-readout">
              <div class="selection-readout" id="selection-readout">
                <span class="chip">selectionStart=<b data-sel="start">0</b></span>
                <span class="chip">selectionEnd=<b data-sel="end">0</b></span>
                <span class="chip">direction=<b data-sel="direction">none</b></span>
                <span class="chip">draftLength=<b data-sel="length">0</b></span>
              </div>
              <div class="commit-readout" data-role="commit"></div>
            </div>
          </section>

          <section class="panel" aria-label="候选词列表">
            <h2>候选词列表 <span class="count" data-role="list-count"></span></h2>
            <div id="candidate-list" class="candidate-list" role="listbox" aria-label="候选词列表"></div>
          </section>

          <section class="panel">
            <h2>回放脚本（确定性合成输入）</h2>
            <details class="script-details" open>
              <summary>查看 32 轮脚本：每轮 mover / 焦点业务编号 / 未提交文本 / 选区</summary>
              <div class="script-table-wrap">
                <table class="script-table">
                  <thead><tr>
                    <th>轮</th><th>移到队首</th><th>焦点业务编号</th><th>未提交文本</th><th>选区 start:end dir</th>
                  </tr></thead>
                  <tbody data-role="script-body"></tbody>
                </table>
              </div>
            </details>
            <ul class="invariants">
              <li>行节点以 <code>data-biz-id="BIZ-XXXX"</code> 为稳定身份；正确实现只移动节点、不重建。</li>
              <li>每轮插入行节点数预算 <code>≤ 1</code>（首次建立 ${POOL_SIZE} 行另计）。</li>
              <li>焦点按业务编号设置 <code>data-focused</code> 与 <code>aria-activedescendant</code>。</li>
              <li>可在输入框中按 <code>↑/↓</code> 移动焦点、<code>Enter</code> 提交、<code>Esc</code> 清空；点击候选同样提交。</li>
            </ul>
          </section>
        </div>

        <div>
          <section class="panel" aria-label="插入与状态核验指标">
            <h2>实时指标与核验</h2>
            <div class="metrics-grid">
              <div class="metric-card">
                <div class="metric-label">实现模式</div>
                <div class="metric-value" style="font-size:15px;line-height:1.4;padding-top:6px" data-metric="mode">${MODE === 'rebuild' ? '整表重建' : 'Keyed 复用'}</div>
                <div class="metric-note">${MODE_TEXT}</div>
              </div>
              <div class="metric-card">
                <div class="metric-label">首次建立行节点（另计）</div>
                <div class="metric-value" data-metric="initial-rows">${POOL_SIZE}</div>
                <div class="metric-note">页面加载时一次性创建</div>
              </div>
              <div class="metric-card">
                <div class="metric-label">本轮回放最大单轮插入</div>
                <div class="metric-value good" data-metric="max-per-round">–</div>
                <div class="metric-note">题面预算：每轮 ≤ 1</div>
              </div>
              <div class="metric-card">
                <div class="metric-label">回放插入调用合计</div>
                <div class="metric-value" data-metric="replay-api">–</div>
                <div class="metric-note">包装 appendChild/insertBefore 计数</div>
              </div>
              <div class="metric-card">
                <div class="metric-label">回放期间新建行节点</div>
                <div class="metric-value good" data-metric="replay-created">–</div>
                <div class="metric-note">正确实现应为 0</div>
              </div>
              <div class="metric-card">
                <div class="metric-label">MutationObserver 新增行</div>
                <div class="metric-value" data-metric="mo-added">–</div>
                <div class="metric-note">真实 DOM 变更口径（含首次）</div>
              </div>
              <div class="metric-card">
                <div class="metric-label">当前列表行节点总数</div>
                <div class="metric-value" data-metric="row-count">${POOL_SIZE}</div>
                <div class="metric-note">应始终等于候选池大小</div>
              </div>
              <div class="metric-card">
                <div class="metric-label">已回放轮数</div>
                <div class="metric-value" data-metric="rounds-done">0</div>
                <div class="metric-note">32 或 45 连续轮</div>
              </div>
            </div>
            <div class="check-banner idle" data-role="check">尚未运行核验。</div>
            <ul class="round-log" data-role="round-log" aria-label="逐轮插入日志"></ul>
          </section>
        </div>
      </div>

      <footer class="page-footer">
        本页全部使用本地合成候选与确定性脚本，仅通过 localhost 静态服务访问；
        不联网安装、不访问外部目标、不读取凭据。测试：<code>npm test</code> 或
        <code>bash scripts/run-tests.sh</code>（Node 单元测试 + 本机 Chrome CDP 浏览器集成测试）。
      </footer>
    </div>
  `;
}

export function mountScenario() {
  const root = document.getElementById('app');
  if (!root) {
    throw new Error('缺少 #app 挂载点');
  }
  renderShell(root);

  const input = el('#composition-input');
  const listElement = el('#candidate-list');
  const statusLine = el('[data-role="status"]');
  const checkBanner = el('[data-role="check"]');
  const roundLog = el('[data-role="round-log"]');
  const scriptBody = el('[data-role="script-body"]');
  const commitReadout = el('[data-role="commit"]');
  const listCount = el('[data-role="list-count"]');
  const selStart = el('[data-sel="start"]');
  const selEnd = el('[data-sel="end"]');
  const selDirection = el('[data-sel="direction"]');
  const selLength = el('[data-sel="length"]');
  const pacedCheckbox = el('[data-control="paced"]');

  const metricNodes = {
    maxPerRound: el('[data-metric="max-per-round"]'),
    replayApi: el('[data-metric="replay-api"]'),
    replayCreated: el('[data-metric="replay-created"]'),
    moAdded: el('[data-metric="mo-added"]'),
    rowCount: el('[data-metric="row-count"]'),
    roundsDone: el('[data-metric="rounds-done"]'),
  };

  const pool = createCandidatePool(POOL_SIZE);
  const script32 = buildReplayScript({ rounds: REPLAY_ROUNDS_SHORT, seed: DEFAULT_SEED });
  const script45 = buildReplayScript({ rounds: REPLAY_ROUNDS_LONG, seed: DEFAULT_SEED });

  const meter = new InsertionMeter(listElement);
  meter.setPhase('init');

  const ListConstructor = MODE === 'rebuild' ? RebuildCandidateList : KeyedCandidateList;
  const candidateList = new ListConstructor(listElement, {
    inputEl: input,
    candidates: pool,
    meter,
    onSelect: (bizId) => handleSelectCandidate(bizId),
  });
  const composition = new CompositionInput(input);

  listCount.textContent = `共 ${candidateList.currentOrderIds().length} 行`;
  renderScriptTable(script32);
  updateSelectionReadout();

  let engine = null;
  let playing = false;
  let playToken = 0;
  let lastCheck = null;

  function setStatus(text) {
    statusLine.innerHTML = text;
  }

  function updateSelectionReadout() {
    const sel = composition.readSelection();
    selStart.textContent = String(sel.start ?? 0);
    selEnd.textContent = String(sel.end ?? 0);
    selDirection.textContent = sel.direction ?? 'none';
    selLength.textContent = String(input.value.length);
  }

  function renderScriptTable(script) {
    scriptBody.innerHTML = '';
    for (const round of script.rounds) {
      const tr = document.createElement('tr');
      const cells = [
        String(round.round),
        round.moverId,
        round.focusId,
        round.draft,
        `${round.selection.start}:${round.selection.end}:${round.selection.direction}`,
      ];
      for (const text of cells) {
        const td = document.createElement('td');
        td.textContent = text;
        tr.appendChild(td);
      }
      scriptBody.appendChild(tr);
    }
  }

  function renderMetrics(scriptForRounds) {
    const summary = meter.summary();
    metricNodes.maxPerRound.textContent = summary.apiByRound.length
      ? String(summary.apiMaxPerRound)
      : '–';
    metricNodes.maxPerRound.className = `metric-value ${summary.apiMaxPerRound <= 1 ? 'good' : 'bad'}`;
    metricNodes.replayApi.textContent = String(summary.replayApiTotal);
    metricNodes.replayCreated.textContent = String(summary.replayCreated);
    metricNodes.replayCreated.className = `metric-value ${summary.replayCreated === 0 ? 'good' : 'bad'}`;
    metricNodes.moAdded.textContent = String(summary.moAddedTotal);
    metricNodes.rowCount.textContent = String(summary.rowCount);
    metricNodes.roundsDone.textContent = String(engine ? engine.cursor : 0);
    listCount.textContent = `共 ${summary.rowCount} 行`;
    void scriptForRounds;
  }

  function appendLog(report) {
    const li = document.createElement('li');
    const r = document.createElement('span');
    r.className = 'log-r';
    r.textContent = `r${String(report.round).padStart(2, '0')}`;
    const insert = document.createElement('span');
    insert.className = `log-insert${report.insertCount > 1 ? ' over' : ''}`;
    insert.textContent = `插入×${report.insertCount}`;
    const detail = document.createElement('span');
    detail.className = 'log-detail';
    detail.textContent = `move ${report.moverId} → 队首；焦点 ${report.focusId}；选区 ${report.selection.start}:${report.selection.end}:${report.selection.direction}`;
    li.append(r, insert, detail);
    roundLog.prepend(li);
    while (roundLog.children.length > 12) {
      roundLog.lastElementChild.remove();
    }
  }

  function renderCheckBanner(check) {
    if (!check) {
      checkBanner.className = 'check-banner idle';
      checkBanner.textContent = '尚未运行核验。';
      return;
    }
    if (check.ok && check.budgetOk) {
      checkBanner.className = 'check-banner pass';
      checkBanner.textContent =
        `✓ 核验通过：${check.checkedRounds} 轮全部满足——最新顺序、焦点按业务编号延续、` +
        `节点身份稳定、选区方向/起止与未提交文本延续、每轮插入 ≤ 1。`;
      return;
    }
    if (check.mode === 'rebuild' && check.functionalOk && !check.budgetOk) {
      checkBanner.className = 'check-banner warn';
      checkBanner.textContent =
        `● 缺陷现象已复现（对照页预期）：${check.checkedRounds} 轮中顺序/焦点/选区/文本均正确延续，` +
        `但每轮整表重建插入 ${check.metrics.apiMaxPerRound} 个行节点，` +
        `${check.checkedRounds} 轮合计 ${check.metrics.replayApiTotal} 次插入/新建` +
        `（32 候选 × 32 轮 = 1024），违反“每轮最多 1 个”预算。请打开正确实现页对照。`;
      return;
    }
    const budgetLines = (check.budgetViolations || [])
      .slice(0, 12)
      .map((item) => `[r${item.round}] 插入行节点 ${item.insertCount} > 1`);
    checkBanner.className = 'check-banner fail';
    checkBanner.textContent = `✗ 核验发现问题：\n` +
      [...check.failures, ...budgetLines].slice(0, 16).join('\n');
  }

  function handleSelectCandidate(bizId) {
    const candidate = pool.find((item) => item.id === bizId);
    if (!candidate) {
      return;
    }
    input.value = candidate.label;
    input.setSelectionRange(candidate.label.length, candidate.label.length, 'none');
    commitReadout.textContent = `已选择业务编号 ${candidate.id}（${candidate.label}）—— 合成提交，不离开本机页面。`;
    updateSelectionReadout();
  }

  function setButtonsDisabled(disabled) {
    document.querySelectorAll('button.btn[data-action]').forEach((button) => {
      if (button.dataset.action === 'reset') {
        return;
      }
      button.disabled = disabled;
    });
  }

  /**
   * 运行一段回放。
   * @param {number} rounds 32 或 45（也支持其它正整数，测试用）
   * @param {{paced?:boolean, delay?:number}} options
   */
  async function play(rounds = REPLAY_ROUNDS_SHORT, options = {}) {
    if (playing) {
      return { skipped: true, reason: 'already-playing' };
    }
    const { paced = pacedCheckbox.checked, delay = 90 } = options;
    playing = true;
    const token = ++playToken;
    setButtonsDisabled(true);
    roundLog.innerHTML = '';
    checkBanner.className = 'check-banner idle';
    checkBanner.textContent = `正在回放 ${rounds} 轮…`;

    try {
      const script = rounds === REPLAY_ROUNDS_SHORT && MODE === 'keyed'
        ? script32
        : rounds === REPLAY_ROUNDS_LONG
          ? script45
          : buildReplayScript({ rounds, seed: DEFAULT_SEED });

      meter.beginReplay();
      engine = new ScenarioEngine({ list: candidateList, composition, meter, script });
      composition.focus();
      commitReadout.textContent = '';

      const failures = [];
      const budgetViolations = [];
      const reports = [];

      const consume = (report) => {
        reports.push(report);
        const round = script.rounds[report.round - 1];
        // 功能不变量（顺序/焦点身份/选区/文本/焦点保留）每轮都查；
        // 插入预算单独统计，因为缺陷对照页的预期症状正是预算被违反。
        const functionalProblems = checkRoundState(
          { list: candidateList, composition, input },
          round,
        );
        if (functionalProblems.length) {
          failures.push(...functionalProblems.map((problem) => `[r${report.round}] ${problem}`));
        }
        if (report.insertCount > 1) {
          budgetViolations.push({ round: report.round, insertCount: report.insertCount });
        }
        appendLog(report);
        updateSelectionReadout();
        renderMetrics(script);
      };

      if (paced) {
        await engine.playPaced({
          delay,
          isCancelled: () => token !== playToken,
          onRound: consume,
        });
      } else {
        // 必须“每步之后立即检查”，不能先 playInstant 再统一检查，
        // 否则所有轮次的断言都会作用在最终 DOM 状态上。
        while (!engine.finished) {
          consume(engine.step());
        }
      }

      // 等 MutationObserver 投递，指标面板的 MO 口径才完整。
      await meter.flush();
      renderMetrics(script);

      const metrics = meter.summary();
      const budgetOk = metrics.apiMaxPerRound <= 1;
      const functionalOk = failures.length === 0 && engine.cursor === script.rounds.length;
      // 正确实现：功能与预算都必须通过；缺陷对照页：功能延续即可，预算违反是预期复现。
      const ok = MODE === 'rebuild' ? functionalOk : functionalOk && budgetOk;

      const check = {
        ok,
        functionalOk,
        budgetOk,
        mode: MODE,
        checkedRounds: script.rounds.length,
        failures,
        budgetViolations,
        reports,
        metrics,
      };
      lastCheck = check;
      renderCheckBanner(check);

      const verdict = MODE === 'rebuild'
        ? (functionalOk
          ? `功能状态全部延续；缺陷已复现：单轮最大插入 <strong>${metrics.apiMaxPerRound}</strong>，合计 <strong>${metrics.replayApiTotal}</strong>（期望 1024）`
          : '缺陷页出现功能状态问题')
        : (ok
          ? '全部不变量通过（含每轮 ≤1 插入预算）'
          : '存在失败项');
      setStatus(
        `回放完成：${script.rounds.length} 轮；单轮最大插入 ` +
        `<strong>${metrics.apiMaxPerRound}</strong>；回放新建行节点 ` +
        `<strong>${metrics.replayCreated}</strong>；${verdict}。`,
      );
      return check;
    } catch (error) {
      const check = {
        ok: false,
        checkedRounds: engine ? engine.cursor : 0,
        failures: [`回放异常：${error && error.stack ? error.stack : String(error)}`],
        reports: [],
        metrics: meter.summary(),
      };
      lastCheck = check;
      renderCheckBanner(check);
      setStatus(`回放异常：${String(error)}`);
      throw error;
    } finally {
      playing = false;
      setButtonsDisabled(false);
    }
  }

  function stepOnce() {
    if (playing) {
      return null;
    }
    if (!engine || engine.finished) {
      // 首次单步或上一段已播完：先恢复初始顺序/选区与计量桶，
      // 保证“单步”始终从第 1 轮、初始列表开始，每轮只发生一次 move-to-front。
      reset();
      engine = new ScenarioEngine({
        list: candidateList,
        composition,
        meter,
        script: script32,
      });
      composition.focus();
    }
    const report = engine.step();
    if (report) {
      const round = script32.rounds[report.round - 1];
      const problems = checkRoundState(
        { list: candidateList, composition, input },
        round,
        report.insertCount,
      );
      if (problems.length) {
        renderCheckBanner({ ok: false, checkedRounds: report.round, failures: problems });
      } else {
        renderCheckBanner({
          ok: true,
          checkedRounds: report.round,
          failures: [],
        });
      }
      appendLog(report);
      updateSelectionReadout();
      renderMetrics(script32);
      setStatus(`单步：第 ${report.round} 轮（mover ${report.moverId}，焦点 ${report.focusId}）。`);
    }
    return report;
  }

  function reset() {
    playToken += 1; // 中止可能正在进行的节奏播放
    playing = false;
    meter.setPhase('idle');
    composition.reset();
    candidateList.sync(pool.map((candidate) => candidate.id), businessId(1));
    meter.beginReplay();
    engine = null;
    lastCheck = null;
    roundLog.innerHTML = '';
    commitReadout.textContent = '';
    renderCheckBanner(null);
    updateSelectionReadout();
    renderMetrics(null);
    setButtonsDisabled(false);
    setStatus('已重置：列表恢复业务编号初始顺序，输入框与选区清空，计量桶清零（首次建立计数保留）。');
  }

  // 控件事件委托
  root.addEventListener('click', (event) => {
    const button = event.target.closest('button.btn[data-action]');
    if (!button) {
      return;
    }
    const action = button.dataset.action;
    if (action === 'play-32') {
      void play(REPLAY_ROUNDS_SHORT, { paced: pacedCheckbox.checked });
    } else if (action === 'play-45') {
      void play(REPLAY_ROUNDS_LONG, { paced: pacedCheckbox.checked });
    } else if (action === 'step') {
      stepOnce();
    } else if (action === 'reset') {
      reset();
    } else if (action === 'selfcheck') {
      void play(REPLAY_ROUNDS_SHORT, { paced: false });
    }
  });

  // 真实键盘交互：焦点始终在输入框，候选焦点走 aria-activedescendant。
  bindCandidateKeyboard(input, candidateList, {
    onNavigate: () => updateSelectionReadout(),
    onSelect: (bizId) => handleSelectCandidate(bizId),
    onEscape: () => {
      composition.reset();
      updateSelectionReadout();
      commitReadout.textContent = '';
    },
  });

  input.addEventListener('input', () => {
    // 人工输入时同步选区读数；回放通过 CompositionInput.apply 直接设置状态。
    updateSelectionReadout();
  });

  // 初始把焦点放到第一个业务候选（仅呈现，不移动 DOM 焦点）。
  candidateList.setFocus(businessId(1));
  renderMetrics(null);

  // 自动化/人工核验句柄。
  window.__IME_SCENARIO__ = {
    mode: MODE,
    seed: DEFAULT_SEED,
    poolSize: POOL_SIZE,
    scripts: { script32, script45 },
    play,
    step: stepOnce,
    reset,
    getLastCheck: () => lastCheck,
    meterSummary: () => meter.summary(),
    getList: () => candidateList,
    getComposition: () => composition,
    getInput: () => input,
    selectionSignature,
  };

  setStatus('就绪：可点击按钮，或在控制台调用 <code>await window.__IME_SCENARIO__.play(32,{paced:false})</code>。');
  return window.__IME_SCENARIO__;
}

// 作为普通脚本/模块加载时自动挂载（index.html 与 buggy.html 均引用本模块）。
if (typeof document !== 'undefined' && document.getElementById('app')) {
  mountScenario();
}
