import { MODES, ALL_MODE_KEYS, INPUT_MIN, INPUT_MAX } from '../core/scenario.mjs';
import { runLazy, runEager, budgetFor } from '../core/controller.mjs';

const modeGrid = document.getElementById('modeGrid');
const inputCountEl = document.getElementById('inputCount');
const inputCountLabel = document.getElementById('inputCountLabel');
const resultCard = document.getElementById('resultCard');
const resultPanels = document.getElementById('resultPanels');

for (const key of ALL_MODE_KEYS) {
  const spec = MODES[key];
  const label = document.createElement('label');
  label.className = 'mode-chip';
  label.innerHTML = `
    <input type="checkbox" value="${key}" ${key !== 'tone' ? 'checked' : ''} />
    <span>
      <strong>${spec.label}</strong>
      <span class="meta"> ｜ ${spec.script} ｜ ${spec.bytes} B ｜ 标识 ${spec.marker}</span>
    </span>`;
  modeGrid.appendChild(label);
}

inputCountEl.addEventListener('input', () => {
  inputCountLabel.textContent = `${inputCountEl.value} 个输入`;
});

function selectedModes() {
  return [...modeGrid.querySelectorAll('input:checked')].map((el) => el.value);
}

function setButtonsDisabled(disabled) {
  for (const id of ['runLazy', 'runEager', 'runBoth']) {
    document.getElementById(id).disabled = disabled;
  }
}

function fmtBytes(n) {
  return `${n} B（${(n / 1024).toFixed(2)} KiB）`;
}

function renderPanel(result, { budget, isEagerBaseline }) {
  const panel = document.createElement('div');
  panel.className = 'result-panel';

  const expected = result.expectedBytes;
  const observed = result.observedBytes;
  const loaded = result.loadedModeKeys;
  const unopened = ALL_MODE_KEYS.filter((key) => !result.modes.includes(key));
  const unopenedFetched = unopened.filter((key) => loaded.includes(key));

  const checks = [];
  if (isEagerBaseline) {
    const eagerOk = observed === result.eagerBaselineBytes && loaded.length === ALL_MODE_KEYS.length;
    checks.push({
      ok: eagerOk,
      text: eagerOk
        ? `反模式复现：每个线程静态拉取全部 3 套，两线程共 ${fmtBytes(observed)}（基线 14 KiB / 三线程 21 KiB）。`
        : '反模式对照数据异常。',
    });
  } else {
    const bytesOk = observed === expected && observed <= budget;
    checks.push({
      ok: bytesOk,
      text: bytesOk
        ? `脚本正文总量 ${fmtBytes(observed)}，等于应加载量且不超过冷访问预算 ${fmtBytes(budget)}。`
        : `脚本正文总量 ${fmtBytes(observed)}，应加载 ${fmtBytes(expected)}，预算 ${fmtBytes(budget)}。`,
    });
    const skipOk = unopenedFetched.length === 0;
    checks.push({
      ok: skipOk,
      text: skipOk
        ? `未打开模式（${unopened.map((k) => MODES[k].label).join('、') || '无'}）零抓取，不参与首次响应。`
        : `未打开模式却被抓取：${unopenedFetched.map((k) => MODES[k].label).join('、')}。`,
    });
    const identityOk = result.modes.every((key) => {
      const sample = result.perMode[key].sample;
      return sample && sample.mode === key && sample.marker === `${MODES[key].marker}#1`;
    });
    checks.push({
      ok: identityOk,
      text: identityOk ? '每个线程返回的标识均属于当前模式自身。' : '存在模式标识不匹配的输出。',
    });
    const countOk = result.modes.every((key) => result.perMode[key].outputCount === result.inputCount);
    checks.push({
      ok: countOk,
      text: countOk ? `每个线程均处理 ${result.inputCount} 个输入（位于 ${INPUT_MIN}–${INPUT_MAX}）。` : '线程输出数量不符。',
    });
  }

  const overallOk = checks.every((c) => c.ok);
  const title = isEagerBaseline ? '反模式对照（eager 静态导入）' : '懒加载方案（动态 import 代码分割）';

  panel.innerHTML = `
    <h3>${title}
      <span class="badge ${overallOk ? 'pass' : 'fail'}">${overallOk ? '通过' : '失败'}</span>
      <span class="badge warn">run ${result.runId}</span>
    </h3>
    <ul>
      ${checks.map((c) => `<li class="${c.ok ? 'ok-text' : 'bad-text'}">${c.ok ? '✓' : '✗'} ${c.text}</li>`).join('')}
    </ul>
    <div class="kv">
      <div><span class="k">打开模式</span>${result.modes.map((k) => MODES[k].label).join('、')}</div>
      <div><span class="k">输入数量</span>${result.inputCount}</div>
      <div><span class="k">实际抓取脚本正文</span>${fmtBytes(observed)}</div>
      <div><span class="k">场景应加载</span>${fmtBytes(expected)}</div>
      <div><span class="k">反模式基线（${result.modes.length} 线程 × 7 KiB）</span>${fmtBytes(result.eagerBaselineBytes)}</div>
      <div><span class="k">整轮墙钟</span>${result.wallMs.toFixed(2)} ms</div>
    </div>
    <table>
      <thead><tr><th>模式线程</th><th class="num">输出数</th><th class="num">首响耗时</th><th class="num">脚本加载</th><th>首条输出标识</th></tr></thead>
      <tbody>
        ${result.modes
          .map((key) => {
            const row = result.perMode[key];
            return `<tr>
              <td>${MODES[key].label}（${MODES[key].marker}）</td>
              <td class="num">${row.outputCount}</td>
              <td class="num">${row.firstResponseMs.toFixed(2)} ms</td>
              <td class="num">${row.loadMs.toFixed(2)} ms</td>
              <td><code>${row.sample.marker}</code></td>
            </tr>`;
          })
          .join('')}
      </tbody>
    </table>
    <details>
      <summary class="muted-text">Resource Timing 明细（仅 modes 目录脚本）</summary>
      <table>
        <thead><tr><th>脚本</th><th class="num">抓取次数</th><th class="num">transferSize</th><th class="num">decodedBodySize</th></tr></thead>
        <tbody>
          ${Object.entries(result.resourceSummary)
            .map(([script, entries]) => `<tr>
              <td><code>${script}</code></td>
              <td class="num">${entries.length}</td>
              <td class="num">${entries.reduce((s, e) => s + (e.transferSize || 0), 0)} B</td>
              <td class="num">${entries.reduce((s, e) => s + (e.decodedBodySize || 0), 0)} B</td>
            </tr>`)
            .join('')}
        </tbody>
      </table>
      <pre class="sample">${JSON.stringify(result.perMode[result.modes[0]].sample, null, 2)}</pre>
    </details>`;
  return panel;
}

async function run(runner, { includeEager = false } = {}) {
  const modes = selectedModes();
  const inputCount = Number(inputCountEl.value);
  resultCard.hidden = false;
  resultPanels.innerHTML = '';
  setButtonsDisabled(true);
  try {
    const lazy = await runner(modes, inputCount);
    resultPanels.appendChild(renderPanel(lazy, { budget: budgetFor(modes), isEagerBaseline: false }));
    if (includeEager) {
      const eager = await runEager(modes, inputCount);
      resultPanels.appendChild(renderPanel(eager, { budget: budgetFor(modes), isEagerBaseline: true }));
    }
  } catch (error) {
    resultPanels.innerHTML = `<div class="result-panel"><h3><span class="badge fail">错误</span></h3><pre class="sample">${String(error)}</pre></div>`;
  } finally {
    setButtonsDisabled(false);
  }
}

document.getElementById('runLazy').addEventListener('click', () => run(runLazy));
document.getElementById('runBoth').addEventListener('click', () => run(runLazy, { includeEager: true }));

// eager 单独按钮：直接以反模式渲染
document.getElementById('runEager').addEventListener('click', async () => {
  const modes = selectedModes();
  const inputCount = Number(inputCountEl.value);
  resultCard.hidden = false;
  resultPanels.innerHTML = '';
  setButtonsDisabled(true);
  try {
    const eager = await runEager(modes, inputCount);
    resultPanels.appendChild(renderPanel(eager, { budget: budgetFor(modes), isEagerBaseline: true }));
  } catch (error) {
    resultPanels.innerHTML = `<div class="result-panel"><h3><span class="badge fail">错误</span></h3><pre class="sample">${String(error)}</pre></div>`;
  } finally {
    setButtonsDisabled(false);
  }
});
