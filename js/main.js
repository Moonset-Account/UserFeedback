/**
 * main.js —— index.html 的装配与交互。
 * 所有数据均为本地合成数据；不发起任何网络请求。
 */

import { createRulerElement, createStudio, createNaiveBenchmark } from './studio.js';
import { createLayoutReadMeter } from './layout-meter.js';
import { verifyStudio, nextFrames } from './geometry.js';
import { CANONICAL_CASES, WIDTH_PRESETS, SWITCH_WIDTH, sampleStats } from './samples.js';

const meter = createLayoutReadMeter();

function renderCanonical() {
  const mount = document.getElementById('canonical-mount');
  if (!mount) return;
  for (const spec of CANONICAL_CASES) {
    const card = document.createElement('section');
    card.className = 'canonical-card';
    card.dataset.canonical = spec.id;

    const title = document.createElement('h3');
    title.className = 'canonical-title';
    title.textContent = spec.title;

    const formula = document.createElement('p');
    formula.className = 'canonical-formula';
    formula.textContent = spec.formula;

    const stage = document.createElement('div');
    stage.className = 'canonical-stage';

    const ruler = createRulerElement({
      totalWidth: spec.total,
      columns: spec.columns,
      dir: spec.dir,
      id: spec.id,
      compact: false,
      highlightExtra: true,
    });
    ruler.classList.add('ruler--canonical');
    stage.appendChild(ruler);

    card.append(title, formula, stage);
    mount.appendChild(card);
  }
}

function setStatus(text, tone = 'info') {
  const el = document.getElementById('switch-status');
  if (el) {
    el.textContent = text;
    el.dataset.tone = tone;
  }
}

function renderStats() {
  const el = document.getElementById('sample-stats');
  if (!el) return;
  const s = sampleStats();
  el.textContent =
    `${s.total} 行样本 · 5 列 ${s.columns5} 行 / 7 列 ${s.columns7} 行 · ` +
    `左起 ${s.ltr} 行 / 右起 ${s.rtl} 行 · 侧栏占 5px 的行 ${s.sidebarRows} 行`;
}

function bootStudio() {
  const mount = document.getElementById('studio-mount');
  if (!mount) return null;
  const studio = createStudio(mount, { initialWidth: WIDTH_PRESETS[0].width });

  const widthReadout = document.getElementById('current-width');
  const buttons = Array.from(document.querySelectorAll('[data-width-preset]'));

  function syncButtons(width) {
    for (const btn of buttons) {
      const active = Number(btn.dataset.widthPreset) === width;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-pressed', String(active));
    }
    if (widthReadout) widthReadout.textContent = String(width);
  }

  async function switchTo(width) {
    const measured = meter.measure(() => studio.applyWidthBatch(width));
    syncButtons(width);
    setStatus(`已一次切换到 ${width}px：批次内布局读取 ${measured.total} 次（预算 ≤ 5），等待帧末核验…`, 'info');

    await nextFrames(2);
    const report = verifyStudio(studio);
    const auditEl = document.getElementById('geometry-report');
    if (auditEl) {
      auditEl.textContent = report.ok
        ? `几何核验通过：${report.passedRows}/${report.rowCount} 行铺满实际宽度，边线方向全部正确`
        : `几何核验失败：${report.failures.length} 项问题`;
      auditEl.dataset.tone = report.ok ? 'ok' : 'bad';
    }
    setStatus(
      `切换完成 ${width}px · 批次内强制布局读取 ${measured.total} 次 · 几何核验 ${report.ok ? '通过' : '失败'}`,
      report.ok ? 'ok' : 'bad',
    );
    return { measured, report };
  }

  for (const btn of buttons) {
    btn.addEventListener('click', () => {
      const width = Number(btn.dataset.widthPreset);
      switchTo(width).catch((error) => {
        console.error(error);
        setStatus(`切换失败：${error.message}`, 'bad');
      });
    });
  }

  syncButtons(studio.width);
  return { studio, switchTo };
}

function bootBenchmark() {
  const button = document.getElementById('run-naive-bench');
  const reportEl = document.getElementById('bench-report');
  const mount = document.getElementById('bench-mount');
  if (!button || !mount) return;

  let benchmark = null;

  button.addEventListener('click', () => {
    if (!benchmark) {
      benchmark = createNaiveBenchmark(mount, { width: WIDTH_PRESETS[0].width });
    }
    const naive = meter.measure(() => benchmark.runNaiveSwitch(SWITCH_WIDTH));
    const batched = meter.measure(() => benchmark.runBatchedSwitch(WIDTH_PRESETS[0].width));
    if (reportEl) {
      reportEl.innerHTML =
        `朴素逐行反例：<b>${naive.total}</b> 次布局强制读取` +
        `（offsetWidth ×${naive.counts.offsetWidth ?? 0}、offsetHeight ×${naive.counts.offsetHeight ?? 0}）` +
        ` —— 对应题面 37 行 38 次布局；同夹具优化批处理：<b>${batched.total}</b> 次。` +
        `<br>原生 LayoutCount 的权威数值请运行 <code>npm run audit:layout</code>（Chrome CDP）。`;
      reportEl.dataset.tone = 'warn';
    }
  });
}

/** 供 CDP 审计脚本调用的稳定钩子。 */
function installAuditHooks(booted) {
  const { studio, switchTo } = booted;
  let benchmark = null;

  window.__AUDIT__ = {
    ready: true,
    get width() {
      return studio.width;
    },
    /**
     * 优化批处理切换：直接复用与点击按钮完全相同的 switchTo 流程
     * （同一 meter 计量、按钮/读数/状态同步、两帧后几何核验）。
     * CDP 围绕此 Promise 统计原生 LayoutCount。
     */
    async runBatchedSwitch(width = SWITCH_WIDTH) {
      const { measured, report } = await switchTo(width);
      return {
        width,
        meterTotal: measured.total,
        meterCounts: measured.counts,
        geometryOk: report.ok,
        passedRows: report.passedRows,
        rowCount: report.rowCount,
        failures: report.failures.slice(0, 20),
      };
    },
    /** 再切回标准宽度，验证连续批次同样达标。 */
    async runSwitchBack(width = WIDTH_PRESETS[0].width) {
      const { measured, report } = await switchTo(width);
      return { width, meterTotal: measured.total, geometryOk: report.ok, failures: report.failures.slice(0, 20) };
    },
    /** 朴素反例：在独立 37 行夹具上精确复现 38 次强制布局读取。 */
    runNaiveBenchmark() {
      if (!benchmark) {
        benchmark = createNaiveBenchmark(document.getElementById('bench-mount'), {
          width: WIDTH_PRESETS[0].width,
        });
      }
      const measured = meter.measure(() => benchmark.runNaiveSwitch(SWITCH_WIDTH));
      return { meterTotal: measured.total, counts: measured.counts };
    },
    /** 优化版在同一基准夹具上的批次计数。 */
    runBatchedOnBenchmark() {
      if (!benchmark) {
        benchmark = createNaiveBenchmark(document.getElementById('bench-mount'), {
          width: WIDTH_PRESETS[0].width,
        });
      }
      const measured = meter.measure(() => benchmark.runBatchedSwitch(SWITCH_WIDTH));
      return { meterTotal: measured.total, counts: measured.counts };
    },
    verify: () => verifyStudio(studio),
  };
}

renderCanonical();
renderStats();
const booted = bootStudio();
bootBenchmark();
if (booted) installAuditHooks(booted);
