// 仪表页面入口（index.html 以 <script type="module" src="./src/app.js"> 加载）。
// 纯前端、零依赖；所有输入均来自本地合成场景或脚本化边界用例。

import { generateScenario, PRESET_32, PRESET_45, buildByteCurves } from './scenario.js';
import { buildBoundaryScript, boundaryTotals } from './boundary.js';
import { ReplayController } from './replay.js';
import { checkInvariants } from './tracker.js';
import { formatBytes } from './meter.js';
import {
  renderCurrentSequence,
  renderLineageArchive,
  renderEventLog,
  renderRejectionList,
  renderInvariants,
  renderByteCharts,
  esc,
} from './ui.js';

const $ = (id) => document.getElementById(id);

const RUN_KEYS = {
  'preset-32': () => {
    const scenario = generateScenario(PRESET_32);
    return {
      kind: 'scenario',
      scenario,
      run: {
        name: scenario.name,
        steps: scenario.updates.map((u) => ({
          index: u.index,
          title: `更新 #${u.index} · G${u.gen} 新读数 seq=${u.seq}（16 B）`,
          frame: u.frame,
        })),
      },
    };
  },
  'preset-45': () => {
    const scenario = generateScenario(PRESET_45);
    return {
      kind: 'scenario',
      scenario,
      run: {
        name: scenario.name,
        steps: scenario.updates.map((u) => ({
          index: u.index,
          title: `更新 #${u.index} · G${u.gen} 新读数 seq=${u.seq}（16 B）`,
          frame: u.frame,
        })),
      },
    };
  },
  boundary: () => {
    const script = buildBoundaryScript();
    return {
      kind: 'boundary',
      scenario: null,
      run: {
        name: '边界条件演练（18 步脚本注入）',
        // 适配 ReplayController 的统一 expect 口径（与 runBoundaryScript 同源断言）。
        steps: script.map((s) => ({
          ...s,
          expect: { accepted: s.expectAccepted, reasons: s.expectReasons, frameOk: s.expectFrameOk },
        })),
      },
    };
  },
  custom: (n) => {
    const total = Math.max(1, Math.min(200, Math.floor(Number(n) || 32)));
    const scenario = generateScenario({ updates: total, key: `custom-${total}` });
    return {
      kind: 'scenario',
      scenario,
      run: {
        name: scenario.name,
        steps: scenario.updates.map((u) => ({
          index: u.index,
          title: `更新 #${u.index} · G${u.gen} 新读数 seq=${u.seq}（16 B）`,
          frame: u.frame,
        })),
      },
    };
  },
};

class Dashboard {
  constructor() {
    this.bundle = null;
    this.controller = null;
    this.bindControls();
    this.loadKey('preset-32');
  }

  bindControls() {
    $('scenarioSelect').addEventListener('change', (e) => {
      const key = e.target.value;
      if (key === 'custom') {
        this.loadKey('custom', $('customN').value);
      } else {
        this.loadKey(key);
      }
    });
    $('btnLoadCustom').addEventListener('click', () => this.loadKey('custom', $('customN').value));
    $('customN').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') this.loadKey('custom', $('customN').value);
    });
    $('btnReset').addEventListener('click', () => this.resetRun());
    $('btnStep').addEventListener('click', () => this.controller.step());
    $('btnPlay').addEventListener('click', () => this.togglePlay());
    $('speedSelect').addEventListener('change', (e) => this.controller.setSpeed(Number(e.target.value)));

    // 页面隐藏时自动暂停，避免后台定时器堆积（纯前端体验保护）。
    document.addEventListener('visibilitychange', () => {
      if (document.hidden && this.controller && this.controller.playing) {
        this.controller.pause();
        this.renderAll();
      }
    });
  }

  loadKey(key, customN) {
    // 切换场景前停掉旧控制器的定时器，避免旧回放继续驱动已替换的界面。
    if (this.controller) this.controller.pause();
    const factory = RUN_KEYS[key] || RUN_KEYS['preset-32'];
    this.bundle = factory(customN);
    this.controller = new ReplayController(this.bundle.run, {
      onAdvance: () => this.renderAll(),
      onEnd: () => this.renderAll(),
    });
    this.controller.speed = Number($('speedSelect').value) || 1;
    this.renderModePanel();
    this.renderAll();
  }

  resetRun() {
    this.controller.reset();
    this.renderModePanel();
    this.renderAll();
  }

  togglePlay() {
    if (this.controller.playing) {
      this.controller.pause();
    } else {
      if (this.controller.finished || this.controller.cursor >= this.controller.total) {
        this.controller.reset();
        this.renderModePanel();
      }
      this.controller.play();
    }
    this.renderAll();
  }

  renderModePanel() {
    const panel = $('modePanel');
    if (this.bundle.kind === 'scenario') {
      const s = this.bundle.scenario;
      const curves = buildByteCurves(s);
      const last = curves[curves.length - 1];
      renderByteCharts($('chartPanel'), s);
      panel.innerHTML = `
        <div class="compare-grid">
          <div class="compare-card compare-good">
            <div class="compare-label">正确 · 增量传输（本页面实际路径）</div>
            <div class="compare-value">${formatBytes(last.incrementalBytes)} <span class="compare-exact">= ${s.updates.length} × 16 B</span></div>
            <div class="compare-note">每个更新只携带刚出现的 1 条读数，单帧恒为 16 B，不随历史长度放大。</div>
          </div>
          <div class="compare-card compare-bad">
            <div class="compare-label">题面旧做法 · 每更新重发当前代完整序列</div>
            <div class="compare-value">${formatBytes(last.snapshotBytes)} <span class="compare-exact">= ${last.snapshotBytes} B</span></div>
            <div class="compare-note">半程 ${s.renumberAt}+${s.updates.length - s.renumberAt} 换号；前缀重发按代累计，32 次时恰为题面记录的 4352 B。</div>
          </div>
        </div>`;
    } else {
      const t = boundaryTotals();
      $('chartPanel').innerHTML = `
        <div class="boundary-summary">
          <h4>边界脚本汇总（脚本与期望在 <code>src/boundary.js</code>，测试共用）</h4>
          <ul class="boundary-facts">
            <li>脚本步数：<b>${t.steps}</b>（含重复 / 跳号 / 乱序 / 换号 / 旧代迟到 / CRC / 坏长度 / 批量 / 坏起点）</li>
            <li>链路上实际帧字节合计：<b>${t.wireBytes} B</b>（其中含 1 个 32 B 批量帧与 1 个 15 B 非法帧）</li>
            <li>预期接受读数：<b>${t.expectedAccepted}</b> 条 = <b>${t.expectedAccepted * 16} B</b> 新增读数</li>
            <li>预期拒绝记录：<b>${t.expectedRejections}</b> 条，覆盖全部 7 类原因码</li>
          </ul>
        </div>`;
      panel.innerHTML = `
        <div class="compare-grid">
          <div class="compare-card compare-good">
            <div class="compare-label">边界演练 · 严格接收结果</div>
            <div class="compare-value">${t.expectedAccepted} 条接受 / ${t.expectedRejections} 条拒绝</div>
            <div class="compare-note">逐条结果见右侧事件日志的「预期一致 ✓」标记；浏览器测试页对每一步断言。</div>
          </div>
          <div class="compare-card compare-info">
            <div class="compare-label">核验入口</div>
            <div class="compare-value"><a href="./tests.html" target="_blank" rel="noopener">打开浏览器测试页 →</a></div>
            <div class="compare-note">Node 侧运行 <code>npm test</code>；一键核验 <code>bash scripts/verify.sh</code>。</div>
          </div>
        </div>`;
    }
  }

  renderAll() {
    const c = this.controller;
    if (!c) return;
    const state = c.tracker.getState();
    const { cursor, total } = c;

    // 状态 pill 与进度
    const pill = $('statusPill');
    let statusText = '待开始';
    let statusClass = 'status-idle';
    if (c.playing) { statusText = '回放中'; statusClass = 'status-live'; }
    else if (c.finished || cursor >= total) { statusText = '已完成'; statusClass = 'status-done'; }
    else if (cursor > 0) { statusText = '已暂停'; statusClass = 'status-paused'; }
    pill.textContent = statusText;
    pill.className = `status-pill ${statusClass}`;
    $('progressText').textContent = `更新点 ${cursor} / ${total}`;
    $('progressBarFill').style.width = `${total ? (cursor / total) * 100 : 0}%`;
    $('btnPlay').textContent = c.playing ? '⏸ 暂停' : (cursor > 0 && cursor < total ? '▶ 继续' : '▶ 播放');
    $('btnStep').disabled = cursor >= total;

    // 指标卡
    $('wireValue').textContent = String(c.meter.bytes);
    $('wireSub').textContent = `实际收到 ${c.meter.frames} 个更新帧`;
    $('acceptedValue').textContent = String(state.accepted);
    $('acceptedSub').textContent = `新增读数折合 ${state.acceptedBytes} B（每条 16 B）`;
    $('rejectValue').textContent = String(state.rejections.length);
    const reasonCount = new Map();
    for (const r of state.rejections) reasonCount.set(r.reason, (reasonCount.get(r.reason) || 0) + 1);
    $('rejectSub').textContent = reasonCount.size
      ? Array.from(reasonCount.entries()).map(([k, v]) => `${k}×${v}`).join(' · ')
      : '全部帧符合连续规则';

    // 当前代标题与主表
    if (state.current) {
      $('currentTitle').innerHTML = `当前代完整序列：<span class="gen-badge gen-${state.currentGenId}">G${state.currentGenId}</span>
        <span class="muted">${state.current.readings.length} 条 · 序号 1–${state.current.lastSeq}（每个更新点整体显示）</span>`;
    } else {
      $('currentTitle').textContent = '当前代完整序列';
    }
    renderCurrentSequence($('currentRows'), state);
    renderLineageArchive($('archivePanel'), state);
    renderEventLog($('logList'), c.entries);
    renderRejectionList($('rejectionPanel'), state.rejections);

    // 不变量条（含字节口径）
    const checks = checkInvariants(state);
    if (c.meter.bytes === state.acceptedBytes) {
      checks.push({ id: 'bytes-conserved', label: `字节守恒：接收 ${c.meter.bytes} B = 新增 ${state.accepted} × 16 B`, ok: true });
    } else {
      checks.push({
        id: 'bytes-breakdown',
        label: `字节口径：实发 ${c.meter.bytes} B；接受新读数 ${state.acceptedBytes} B；差额 ${c.meter.bytes - state.acceptedBytes} B 为重复/跳号/坏帧`,
        ok: state.acceptedBytes <= c.meter.bytes,
        warn: true,
      });
    }
    renderInvariants($('invariantStrip'), checks);
    // 给 warn 芯片加样式类
    const chips = $('invariantStrip').querySelectorAll('.check-chip');
    checks.forEach((ch, i) => { if (ch.warn && chips[i]) chips[i].classList.add('check-warn'); });

    this.renderVerdict(state);

    // 日志自动滚到底部
    const logEl = $('logList');
    logEl.scrollTop = logEl.scrollHeight;
  }

  renderVerdict(state) {
    const c = this.controller;
    const banner = $('verdictBanner');
    const lastEntry = c.entries[c.entries.length - 1];

    if (c.cursor === 0) {
      banner.className = 'verdict verdict-idle';
      banner.innerHTML = `已装载 <b>${esc(this.bundle.run.name)}</b>。点击「播放」自动回放，或「单步」逐更新点核验；主表会在每个更新点显示当前代的完整序列。`;
      return;
    }

    if (lastEntry && lastEntry.switched) {
      const s = lastEntry.switched;
      banner.className = 'verdict verdict-switch';
      banner.innerHTML = `⚠️ 第 ${lastEntry.n} 个更新点检测到<b>设备重新编号</b>：旧一代 <b>G${s.from}</b> 的完整序列已独立封存，当前代切换为 <b>G${s.to}</b> 且序号从 1 重新开始；旧一代尾数没有混入新一代主表。`;
      return;
    }

    if (c.finished) {
      if (this.bundle.kind === 'scenario') {
        const s = this.bundle.scenario;
        const curves = buildByteCurves(s);
        const final = curves[curves.length - 1];
        const allContiguous = state.rejections.length === 0;
        const currentOk = state.current && state.current.readings.length === s.updates.length - s.renumberAt;
        if (s.updates.length === 32 && s.renumberAt === 16) {
          banner.className = allContiguous && currentOk ? 'verdict verdict-ok' : 'verdict verdict-bad';
          banner.innerHTML = `✅ 题面 32 次回放完成：页面增量接收 <b>${c.meter.bytes} B</b>，等于新增读数 <b>${state.accepted} 条 × 16 B = ${state.acceptedBytes} B</b>；G1 序列 1–16 封存、G2 序列 1–16 为当前代。对照旧的全序列快照传输为 <b>${final.snapshotBytes} B</b>（正是题面记录的 4352 B，多传 ${final.snapshotBytes - c.meter.bytes} B）。`;
        } else {
          banner.className = allContiguous ? 'verdict verdict-ok' : 'verdict verdict-warn';
          banner.innerHTML = `✅ ${s.updates.length} 次回放完成：增量接收 <b>${c.meter.bytes} B = ${s.updates.length} × 16 B</b>，单更新载荷恒为 16 B，不随历史长度放大；同样场景的全序列快照为 <b>${final.snapshotBytes} B</b>。当前代 G${state.currentGenId} 完整序列 ${state.current ? state.current.readings.length : 0} 条。`;
        }
      } else {
        const matchedCount = c.entries.filter((e) => e.matched).length;
        const allMatched = matchedCount === c.entries.length;
        banner.className = allMatched ? 'verdict verdict-ok' : 'verdict verdict-bad';
        banner.innerHTML = `${allMatched ? '✅' : '❌'} 边界演练完成：<b>${matchedCount}/${c.entries.length}</b> 步实际结果与脚本预期一致；最终当前代 <b>G${state.currentGenId}</b> 序列为 1–${state.current ? state.current.lastSeq : 0}，${state.rejections.length} 条异常帧全部按规则拒绝并留痕。`;
      }
      return;
    }

    // 进行中：简洁的进度结论
    const byteOk = c.meter.bytes === state.acceptedBytes;
    banner.className = byteOk ? 'verdict verdict-info' : 'verdict verdict-warn';
    banner.innerHTML = `第 ${c.cursor}/${c.total} 更新点：当前代 G${state.currentGenId} 已连续接收 <b>${state.current ? state.current.lastSeq : 0}</b> 条；实际接收 <b>${c.meter.bytes} B</b>${byteOk ? ` = 新增 ${state.accepted} × 16 B` : `，接受 ${state.acceptedBytes} B，其余为被拒绝帧`}。`;
  }
}

// 启动
const dashboard = new Dashboard();

// 供本地自动化 / 核验脚本调用的只读+驱动 API（仅 localhost 页面内）。
window.InstrumentDashboard = {
  load: (key, n) => dashboard.loadKey(key, n),
  reset: () => dashboard.resetRun(),
  step: () => dashboard.controller.step(),
  play: () => dashboard.togglePlay(),
  pause: () => dashboard.controller.pause(),
  isPlaying: () => dashboard.controller.playing,
  getState: () => dashboard.controller.tracker.getState(),
  getMetrics: () => ({
    cursor: dashboard.controller.cursor,
    total: dashboard.controller.total,
    wireBytes: dashboard.controller.meter.bytes,
    frames: dashboard.controller.meter.frames,
    accepted: dashboard.controller.tracker.accepted,
    acceptedBytes: dashboard.controller.tracker.acceptedBytes,
    rejections: dashboard.controller.tracker.rejections.length,
    finished: dashboard.controller.finished,
    entries: dashboard.controller.entries.map((e) => ({
      n: e.n, title: e.title, frameBytes: e.frameBytes, acceptedCount: e.acceptedCount,
      reasons: e.reasons, matched: e.matched, switched: e.switched,
    })),
  }),
};

// 支持 ?autoplay=1 供无头核验快速跑完整场。
if (new URLSearchParams(window.location.search).get('autoplay') === '1') {
  setTimeout(() => dashboard.togglePlay(), 300);
}
