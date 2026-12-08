/**
 * 浏览器入口控制器：把场景、缓存策略、MapView、日志与统计面板接起来。
 *
 * 暴露 window.__mapApp 供自动化（CDP）做真实页面冒烟：
 *   await window.__mapApp.runAll('tiles-32', 'versioned')
 *   window.__mapApp.getState()
 */

import { getScenario, flattenRequests } from '../core/scenarios.js';
import { HttpTileSource } from '../core/sources.js';
import { createCache } from '../core/cache.js';
import { verifyDisplayBytes } from '../core/runner.js';
import { MapView } from '../view/map-view.js';

const $ = (id) => document.getElementById(id);

const els = {
  scenarioSelect: $('scenario-select'),
  strategySelect: $('strategy-select'),
  speedRange: $('speed-range'),
  speedValue: $('speed-value'),
  btnRunAll: $('btn-run-all'),
  btnPlay: $('btn-play'),
  btnStep: $('btn-step'),
  btnReset: $('btn-reset'),
  btnZoomIn: $('btn-zoom-in'),
  btnZoomOut: $('btn-zoom-out'),
  btnViewReset: $('btn-view-reset'),
  btnClearLog: $('btn-clear-log'),
  mount: $('map-view-mount'),
  roundTrack: $('round-track'),
  globalVerdict: $('global-verdict'),
  statBytes: $('stat-bytes'),
  statBudget: $('stat-budget'),
  statFetches: $('stat-fetches'),
  statHits: $('stat-hits'),
  statSteps: $('stat-steps'),
  statPairs: $('stat-pairs'),
  verdictLine: $('verdict-line'),
  referenceLine: $('reference-line'),
  logBody: $('log-body'),
};

const SOURCE_LABEL = {
  miss: { text: '图源取回', cls: 'src-miss' },
  fetch: { text: '图源取回', cls: 'src-miss' },
  hit: { text: '缓存命中', cls: 'src-hit' },
  coalesced: { text: '并发合并', cls: 'src-coalesced' },
  'version-refetch': { text: '版本重取', cls: 'src-refetch' },
};

class MapApp {
  constructor() {
    this.view = new MapView(els.mount);
    this.scenarioId = els.scenarioSelect.value;
    this.strategyId = els.strategySelect.value;
    this.speedMs = Number(els.speedRange.value);
    this.player = null;
    this.playing = false;
    this.playTimer = null;
    this.bindUi();
    this.loadScenario(this.scenarioId);
  }

  bindUi() {
    els.scenarioSelect.addEventListener('change', () => {
      this.scenarioId = els.scenarioSelect.value;
      this.resetRun();
      this.loadScenario(this.scenarioId);
    });
    els.strategySelect.addEventListener('change', () => {
      this.strategyId = els.strategySelect.value;
      this.resetRun();
      this.loadScenario(this.scenarioId);
    });
    els.speedRange.addEventListener('input', () => {
      this.speedMs = Number(els.speedRange.value);
      els.speedValue.textContent = `${this.speedMs}ms`;
    });
    els.btnRunAll.addEventListener('click', () => { this.runAll().catch((err) => console.error('runAll 失败：', err)); });
    els.btnPlay.addEventListener('click', () => this.togglePlay());
    els.btnStep.addEventListener('click', () => this.stepOnce().catch((err) => console.error('step 失败：', err)));
    els.btnReset.addEventListener('click', () => this.resetRun());
    els.btnClearLog.addEventListener('click', () => {
      els.logBody.innerHTML = '<div class="log-empty">尚无访问记录。</div>';
    });
    els.btnZoomIn.addEventListener('click', () => this.view.zoomBy(1.25));
    els.btnZoomOut.addEventListener('click', () => this.view.zoomBy(1 / 1.25));
    els.btnViewReset.addEventListener('click', () => this.view.resetView());

    // 视口尺寸变化（或样式表延迟应用）时重新适配，保证网格完整可见。
    this._fitQueued = false;
    this._resizeObserver = new ResizeObserver(() => {
      if (this._fitQueued) return;
      this._fitQueued = true;
      requestAnimationFrame(() => {
        this._fitQueued = false;
        this.view.resetView();
      });
    });
    this._resizeObserver.observe(els.mount);
    window.addEventListener('load', () => this.view.resetView());
  }

  get scenario() {
    return getScenario(this.scenarioId);
  }

  /** 重建网格与参考数字面板（不创建缓存）。 */
  loadScenario(id) {
    const scenario = getScenario(id);
    this.view.setGrid(scenario.cols, scenario.rows);
    this.updateRoundChips(-1, null);
    els.referenceLine.textContent =
      `参考核算：访问 ${scenario.reference.visits} 次 · 不重复对 ${scenario.reference.distinctPairs} · ` +
      `上限 ${scenario.reference.budgetBytes}B ｜ 修复版应取 ${scenario.reference.versionedBytes}B/${scenario.reference.versionedFetches} 次 · ` +
      `坐标单槽基线 ${scenario.reference.coordinateOnlyBytes}B/${scenario.reference.coordinateOnlyFetches} 次（题面样本=3072）`;
    this.setVerdict('选择“跑完三轮”或“单步”开始回放；地图可拖拽/滚轮缩放。', '');
    this.updateStats(null);
    els.globalVerdict.textContent = '待运行';
    els.globalVerdict.className = 'header-badge';
  }

  /** 初始化一次全新回放：新图源计数 + 新缓存 + 游标。 */
  resetRun() {
    this.stopPlay();
    const scenario = this.scenario;
    this.source = new HttpTileSource({ baseUrl: location.origin });
    this.cache = createCache(this.strategyId, this.source);
    this.sequence = flattenRequests(scenario);
    this.cursor = 0;
    this.done = false;
    this.stepRecords = [];
    this.passCount = 0;
    this.failCount = 0;

    // 清空并重建日志表头下的内容
    els.logBody.innerHTML = '';
    this.appendLogPlaceholderIfEmpty();
    this.updateRoundChips(-1, null);
    this.updateStats({
      bytes: 0,
      fetches: 0,
      hits: 0,
      requests: 0,
      steps: 0,
      pass: 0,
      cacheSize: 0,
    });
    this.setVerdict('已重置：计数与缓存清零，等待回放。', '');
    els.globalVerdict.textContent = '待运行';
    els.globalVerdict.className = 'header-badge';
    this.setControlsRunning(false);
  }

  appendLogPlaceholderIfEmpty() {
    if (!els.logBody.children.length) {
      els.logBody.innerHTML = '<div class="log-empty">尚无访问记录。</div>';
    }
  }

  ensureRun() {
    if (!this.cache) this.resetRun();
  }

  /** 执行一个步骤：取块 → 逐字节核验 → 渲染 → 记日志 → 更新统计。 */
  async stepOnce() {
    this.ensureRun();
    if (this.done) return null;
    const req = this.sequence[this.cursor];
    const result = await this.cache.load(req.coord, req.version);
    const verification = verifyDisplayBytes(result.bytes, req.coord, req.version);

    if (verification.byteExact && verification.headerMatches) {
      this.view.showTile(req.coord, req.version, result.bytes);
      this.passCount += 1;
    } else {
      this.view.markTileError(req.coord, verification.reasons.join('; '));
      this.failCount += 1;
    }

    const step = {
      index: this.cursor,
      roundIndex: req.roundIndex,
      coord: req.coord,
      version: req.version,
      status: result.status,
      byteExact: verification.byteExact && verification.headerMatches,
      reasons: verification.reasons,
    };
    this.stepRecords.push(step);
    this.cursor += 1;

    this.appendLogRow(step, result);
    this.updateRoundChips(req.roundIndex, step);
    this.updateStats();

    if (this.cursor >= this.sequence.length) {
      this.done = true;
      this.finishRun();
    }
    return step;
  }

  async togglePlay() {
    if (this.playing) {
      this.stopPlay();
      return;
    }
    this.ensureRun();
    if (this.done) this.resetRun();
    this.playing = true;
    els.btnPlay.textContent = '暂停';
    els.btnRunAll.disabled = true;
    els.btnStep.disabled = true;
    els.globalVerdict.textContent = '回放中…';
    els.globalVerdict.className = 'header-badge is-running';

    const tick = async () => {
      if (!this.playing) return;
      try {
        await this.stepOnce();
      } catch (err) {
        console.error('播放步骤失败：', err);
        this.stopPlay();
        this.setVerdict(`回放中断：${err && err.message ? err.message : err}`, 'fail');
        return;
      }
      if (this.done) {
        this.stopPlay();
        return;
      }
      this.playTimer = setTimeout(tick, this.speedMs);
    };
    tick();
  }

  stopPlay() {
    this.playing = false;
    if (this.playTimer) clearTimeout(this.playTimer);
    this.playTimer = null;
    els.btnPlay.textContent = '播放';
    els.btnRunAll.disabled = false;
    els.btnStep.disabled = false;
  }

  /** 不加延时跑完整个场景（自动化与“跑完三轮”按钮使用）。 */
  async runAll(scenarioId = this.scenarioId, strategyId = this.strategyId) {
    if (this._runningAll) return this.getReport();
    if (scenarioId && scenarioId !== this.scenarioId) {
      els.scenarioSelect.value = scenarioId;
      this.scenarioId = scenarioId;
      this.loadScenario(scenarioId);
    }
    if (strategyId && strategyId !== this.strategyId) {
      els.strategySelect.value = strategyId;
      this.strategyId = strategyId;
    }
    this.stopPlay();
    this.resetRun();
    this._runningAll = true;
    els.btnRunAll.disabled = true;
    els.btnPlay.disabled = true;
    els.btnStep.disabled = true;
    els.globalVerdict.textContent = '回放中…';
    els.globalVerdict.className = 'header-badge is-running';

    try {
      while (!this.done) {
        // 每批让出一次事件循环，保持 UI 可渲染；日志行已逐行插入。
        await this.stepOnce();
        if (this.cursor % 12 === 0) await new Promise((r) => setTimeout(r, 0));
      }
      return this.getReport();
    } finally {
      this._runningAll = false;
      els.btnRunAll.disabled = false;
      els.btnPlay.disabled = false;
      els.btnStep.disabled = false;
    }
  }

  finishRun() {
    const report = this.getReport();
    const { fetchedBytes, budgetBytes } = report;
    if (report.ok && report.withinBudget) {
      const extra = fetchedBytes - budgetBytes;
      if (extra === 0) {
        this.setVerdict(
          `✅ 三轮 ${report.steps} 次显示全部逐字节对应当轮版本；图源取回 ${fetchedBytes}B，` +
            `恰好等于 ${report.pairCount} 个不重复 (坐标,版本) 总字节（上限 ${budgetBytes}B）。`,
          'pass',
        );
        els.globalVerdict.textContent = '核验通过 · 字节最优';
        els.globalVerdict.className = 'header-badge is-pass';
      } else {
        this.setVerdict(
          `✅ 显示全部逐字节正确；图源取回 ${fetchedBytes}B ≤ 上限 ${budgetBytes}B（多出 ${extra}B，策略仍满足约束但非最优）。`,
          'pass',
        );
        els.globalVerdict.textContent = '核验通过';
        els.globalVerdict.className = 'header-badge is-pass';
      }
    } else if (report.ok && !report.withinBudget) {
      this.setVerdict(
        `⚠️ 显示内容全部正确，但图源取回 ${fetchedBytes}B 超过不重复对上限 ${budgetBytes}B（超出 ${fetchedBytes - budgetBytes}B）——` +
          `这正是“画面对、取数多”的缓存缺陷。`,
        'warn',
      );
      els.globalVerdict.textContent = '取数超上限';
      els.globalVerdict.className = 'header-badge is-fail';
    } else {
      this.setVerdict(`❌ 存在 ${report.failCount} 次显示字节与轮次版本不符，请查看日志红色行。`, 'fail');
      els.globalVerdict.textContent = '字节核验失败';
      els.globalVerdict.className = 'header-badge is-fail';
    }
    this.updateRoundChips(-1, null, true);
  }

  getReport() {
    const scenario = this.scenario;
    const budget = scenario.reference.budgetBytes;
    const fetchedBytes = this.cache ? this.cache.stats.bytesFromSource : 0;
    return {
      scenarioId: scenario.id,
      strategyId: this.strategyId,
      ok: this.failCount === 0 && this.cursor === this.sequence.length,
      allByteExact: this.failCount === 0,
      steps: this.stepRecords.length,
      passCount: this.passCount,
      failCount: this.failCount,
      fetchedBytes,
      budgetBytes: budget,
      pairCount: scenario.reference.distinctPairs,
      stats: this.cache ? { ...this.cache.stats } : null,
      withinBudget: fetchedBytes <= budget,
      equalBudget: fetchedBytes === budget,
    };
  }

  getState() {
    return {
      scenarioId: this.scenarioId,
      strategyId: this.strategyId,
      cursor: this.cursor ?? 0,
      total: this.sequence ? this.sequence.length : 0,
      done: !!this.done,
      report: this.stepRecords ? this.getReport() : null,
    };
  }

  appendLogRow(step, result) {
    const empty = els.logBody.querySelector('.log-empty');
    if (empty) empty.remove();

    const row = document.createElement('div');
    row.className = 'log-row';
    row.dataset.index = String(step.index);

    const sourceInfo = SOURCE_LABEL[step.status] || { text: step.status, cls: '' };
    const checkText = step.byteExact ? '✓ 逐字节一致' : '✗ 不一致';
    const checkCls = step.byteExact ? 'cell-ok' : 'cell-bad';

    row.innerHTML =
      `<span>${step.index + 1}</span>` +
      `<span>R${step.roundIndex + 1}</span>` +
      `<span>(${step.coord.x},${step.coord.y})</span>` +
      `<span>v${step.version}</span>` +
      `<span class="${sourceInfo.cls}">${sourceInfo.text}</span>` +
      `<span class="${checkCls}">${checkText}</span>`;
    if (!step.byteExact && step.reasons && step.reasons.length) {
      row.title = step.reasons.join('; ');
    }
    els.logBody.appendChild(row);
    // 自动滚到底部（日志上限由容器滚动处理；最多保留 400 行 DOM）。
    if (els.logBody.children.length > 400) {
      els.logBody.removeChild(els.logBody.firstElementChild);
    }
    els.logBody.scrollTop = els.logBody.scrollHeight;
  }

  updateRoundChips(currentRound, _step, finished = false) {
    const chips = els.roundTrack.querySelectorAll('.round-chip');
    chips.forEach((chip, i) => {
      const state = chip.querySelector('.round-state');
      chip.classList.remove('is-active', 'is-done');
      if (finished || (this.done && i < this.scenario.rounds.length)) {
        chip.classList.add('is-done');
        state.textContent = '完成 ✓';
      } else if (i === currentRound) {
        chip.classList.add('is-active');
        const inRound = this.stepRecords.filter((s) => s.roundIndex === i).length;
        const roundTotal = this.scenario.rounds[i].requests.length;
        state.textContent = `${inRound}/${roundTotal}`;
      } else if (this.stepRecords.some((s) => s.roundIndex === i)) {
        chip.classList.add('is-done');
        state.textContent = '完成 ✓';
      } else {
        state.textContent = '未开始';
      }
    });
  }

  updateStats(override = null) {
    const stats = override || (this.cache ? this.cache.stats : null);
    const report = this.stepRecords ? this.getReport() : null;
    els.statBytes.textContent = stats ? String(stats.bytesFromSource ?? 0) : '—';
    els.statBudget.textContent = this.scenario.reference.budgetBytes;
    els.statFetches.textContent = stats ? String(stats.fetches ?? 0) : '—';
    if (stats) {
      const coalesced = stats.coalesced || 0;
      els.statHits.textContent = `${stats.hits ?? 0}${coalesced ? ` + ${coalesced}合并` : ''}`;
    } else {
      els.statHits.textContent = '—';
    }
    els.statSteps.textContent = report ? `${report.steps} / ${report.passCount}` : '—';
    els.statPairs.textContent = this.cache ? String(this.cache.size()) : '—';
  }

  setVerdict(text, tone) {
    els.verdictLine.textContent = text;
    els.verdictLine.className = `verdict-line${tone ? ` is-${tone}` : ''}`;
  }

  setControlsRunning(running) {
    els.btnRunAll.disabled = running;
    els.btnStep.disabled = running;
  }
}

// 启动应用（模块脚本默认 defer，DOM 已就绪）。
const app = new MapApp();
window.__mapApp = app;
