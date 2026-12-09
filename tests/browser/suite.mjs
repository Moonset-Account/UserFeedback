// 浏览器端真实测试：模块工作线程、动态 import、Resource Timing、边界与错误路径。
import { MODES, ALL_MODE_KEYS, INPUT_MIN, INPUT_MAX, ScenarioError } from '../../src/core/scenario.mjs';
import { runLazy, runEager, budgetFor } from '../../src/core/controller.mjs';
import { assertInputCount, buildInputs, expectedModeBytes } from '../../src/core/scenario.mjs';

const resultsEl = document.getElementById('results');
const summaryEl = document.getElementById('summary');
const results = [];

function record(name, passed, detail = '') {
  results.push({ name, passed, detail });
  const line = document.createElement('div');
  line.className = 'test-line';
  line.innerHTML = `<span class="${passed ? 'ok-text' : 'bad-text'}">${passed ? '✓ PASS' : '✗ FAIL'}</span><span class="name"></span>`;
  line.querySelector('.name').textContent = name;
  if (detail) {
    const d = document.createElement('div');
    d.className = 'detail';
    d.textContent = detail;
    line.appendChild(d);
  }
  resultsEl.appendChild(line);
}

async function test(name, fn) {
  try {
    const detail = await fn();
    record(name, true, detail || '');
  } catch (error) {
    record(name, false, error && error.stack ? error.stack : String(error));
  }
}

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

function onlyLoaded(result, expectedKeys) {
  const got = [...result.loadedModeKeys].sort();
  const want = [...expectedKeys].sort();
  assert(
    got.length === want.length && got.every((k, i) => k === want[i]),
    `抓取模式集合不符：期望 [${want.join(',')}]，实际 [${got.join(',')}]`,
  );
}

function assertIdentity(result) {
  for (const key of result.modes) {
    const row = result.perMode[key];
    assert(row.outputCount === result.inputCount, `${key} 输出数 ${row.outputCount} != 输入数 ${result.inputCount}`);
    for (const output of row.sample ? [row.sample] : []) {
      assert(output.mode === key, `标识模式字段错误：${output.mode} != ${key}`);
      assert(output.marker.startsWith(MODES[key].marker + '#'), `标识前缀错误：${output.marker}`);
      assert(output.handledBy === MODES[key].marker, `handledBy 错误：${output.handledBy}`);
    }
  }
}

// T1 冷访问 A：只开轮廓 + 网版，最少输入 24（下边界）
await test('T1 冷访问·轮廓+网版·24 输入：正文总量恰为 5 KiB 且不超预算', async () => {
  const result = await runLazy(['contour', 'screen'], INPUT_MIN);
  assertIdentity(result);
  onlyLoaded(result, ['contour', 'screen']);
  assert(result.observedBytes === 5 * 1024, `observedBytes=${result.observedBytes}`);
  assert(result.observedBytes <= budgetFor(['contour', 'screen']), '超出 5 KiB 预算');
  assert(result.perMode.contour.outputCount === 24 && result.perMode.screen.outputCount === 24, '输出数应为 24');
  return `抓取 ${result.observedBytes} B；预算 5120 B；每线程 24 条输出`;
});

// T2 冷访问 B：只开色阶 + 网版，最多输入 37（上边界）
await test('T2 冷访问·色阶+网版·37 输入：正文总量恰为 6 KiB 且不超预算', async () => {
  const result = await runLazy(['tone', 'screen'], INPUT_MAX);
  assertIdentity(result);
  onlyLoaded(result, ['tone', 'screen']);
  assert(result.observedBytes === 6 * 1024, `observedBytes=${result.observedBytes}`);
  assert(result.observedBytes <= budgetFor(['tone', 'screen']), '超出 6 KiB 预算');
  assert(result.perMode.tone.outputCount === 37 && result.perMode.screen.outputCount === 37, '输出数应为 37');
  return `抓取 ${result.observedBytes} B；预算 6144 B；每线程 37 条输出`;
});

// T3 未打开模式零抓取（两次题面冷访问分别核验）
await test('T3 未打开模式不产生任何抓取、不拖慢首次响应', async () => {
  const a = await runLazy(['contour', 'screen'], 30);
  const b = await runLazy(['tone', 'screen'], 30);
  assert(!a.loadedModeKeys.includes('tone'), '场景 A 抓取了未打开的色阶脚本');
  assert(a.resourceSummary[MODES.tone.script].length === 0, '色阶脚本存在 Resource Timing 条目');
  assert(!b.loadedModeKeys.includes('contour'), '场景 B 抓取了未打开的轮廓脚本');
  assert(b.resourceSummary[MODES.contour.script].length === 0, '轮廓脚本存在 Resource Timing 条目');
  const aBytes = Object.values(a.resourceSummary).flat().reduce((s, e) => s + (e.transferSize || 0), 0);
  assert(aBytes > 0, '冷访问令牌下 transferSize 应反映真实网络抓取');
  return `A 色阶条目=0；B 轮廓条目=0；A 冷抓取 transferSize 合计 ${aBytes} B`;
});

// T4 每线程返回当前模式自己的标识（全三模式、中间输入数）
await test('T4 三种模式各自线程的输出标识互斥且属于本模式', async () => {
  const result = await runLazy(['contour', 'tone', 'screen'], 31);
  for (const key of ALL_MODE_KEYS) {
    const sample = result.perMode[key].sample;
    assert(sample.mode === key, `${key} 线程输出了别的模式标识`);
    assert(sample.marker === `${MODES[key].marker}#1`, `首条标识异常：${sample.marker}`);
    assert(sample.value === 'synthetic-input-1', '合成输入内容未透传');
  }
  return 'CONTOUR#1 / TONE#1 / SCREEN#1 均由各自线程产出';
});

// T5 边界值 24 与 37 被接受；23 与 38 被拒绝（同构规则层）
await test('T5 输入数量边界：24/37 接受，23/38/非整数拒绝', async () => {
  assert(assertInputCount(24) === undefined && assertInputCount(37) === undefined, '合法边界被拒绝');
  assert(buildInputs(24).length === 24 && buildInputs(37).length === 37, '边界输入构造失败');
  for (const bad of [23, 38, 0, -1, 24.5, NaN, null]) {
    let threw = false;
    try { assertInputCount(bad); } catch (e) { threw = e instanceof ScenarioError; }
    assert(threw, `非法输入数量未被拒绝：${String(bad)}`);
  }
  return '24、37 通过；23、38、0、-1、24.5、NaN、null 全部抛 ScenarioError';
});

// T6 非法模式与空模式列表
await test('T6 模式选择边界：空列表、未知模式、重复模式被拒绝', async () => {
  const { assertModes } = await import('../../src/core/scenario.mjs');
  for (const bad of [[], ['unknown'], ['contour', 'contour'], null]) {
    let threw = false;
    try { assertModes(bad); } catch (e) { threw = e instanceof ScenarioError; }
    assert(threw, `非法模式列表未被拒绝：${JSON.stringify(bad)}`);
  }
  return '空列表 / 未知模式 / 重复模式 / null 全部抛 ScenarioError';
});

// T7 全新线程 + 冷令牌：同一模式两个独立场景各自产生独立抓取
await test('T7 全新线程不复用：同模式两次冷访问各自抓取一次脚本', async () => {
  const first = await runLazy(['contour'], 25);
  const second = await runLazy(['contour'], 26);
  assert(first.runId !== second.runId, 'runId 应当唯一');
  assert(first.resourceSummary['contour.mjs'].length === 1, '第一次应抓取 1 次轮廓脚本');
  assert(second.resourceSummary['contour.mjs'].length === 1, '第二次应抓取 1 次轮廓脚本');
  assert(
    first.resourceSummary['contour.mjs'][0].name !== second.resourceSummary['contour.mjs'][0].name,
    '两次冷访问 URL 令牌应不同',
  );
  return `两次独立抓取：${first.resourceSummary['contour.mjs'][0].name} vs ${second.resourceSummary['contour.mjs'][0].name}`;
});

// T8 单模式边界体量
await test('T8 单开轮廓仅 1 KiB、单开网版仅 4 KiB', async () => {
  const c = await runLazy(['contour'], 24);
  const s = await runLazy(['screen'], 37);
  assert(c.observedBytes === 1024, `轮廓实际 ${c.observedBytes} B`);
  assert(s.observedBytes === 4096, `网版实际 ${s.observedBytes} B`);
  onlyLoaded(c, ['contour']);
  onlyLoaded(s, ['screen']);
  return `轮廓 ${c.observedBytes} B；网版 ${s.observedBytes} B`;
});

// T9 反模式对照：eager 每线程静态拉走三套，两线程 14 KiB
await test('T9 反模式复现：eager 两线程各拉三套共 14 KiB', async () => {
  const result = await runEager(['contour', 'screen'], 24);
  assert(result.loadedModeKeys.length === 3, `eager 应加载全部三套，实际 ${result.loadedModeKeys.length}`);
  assert(result.observedBytes === 14 * 1024, `反模式应为 14336 B，实际 ${result.observedBytes} B`);
  assert(result.observedBytes > budgetFor(['contour', 'screen']), '反模式必须超出懒加载预算 5 KiB');
  assertIdentity(result);
  return `eager 抓取 ${result.observedBytes} B（14 KiB），是懒加载 5 KiB 的 2.8 倍`;
});

// T10 预算表与应加载量一致性
await test('T10 题面两次冷访问预算与模式脚本体量自洽', async () => {
  assert(budgetFor(['contour', 'screen']) === 5 * 1024, '轮廓+网版预算应为 5 KiB');
  assert(budgetFor(['tone', 'screen']) === 6 * 1024, '色阶+网版预算应为 6 KiB');
  assert(expectedModeBytes(['contour', 'screen']) === 5 * 1024, '轮廓+网版应加载量计算错误');
  assert(expectedModeBytes(['tone', 'screen']) === 6 * 1024, '色阶+网版应加载量计算错误');
  assert(expectedModeBytes(['contour', 'tone', 'screen']) === 7 * 1024, '三套合计应为 7 KiB');
  return '1+4=5 KiB、2+4=6 KiB、1+2+4=7 KiB';
});

// T11 真实网络体量与文件声明体量一致（编码/解码双侧）
await test('T11 Resource Timing 正文大小与 1/2/4 KiB 声明逐一吻合', async () => {
  const result = await runLazy(['contour', 'tone', 'screen'], 28);
  for (const key of ALL_MODE_KEYS) {
    const entries = result.resourceSummary[MODES[key].script];
    assert(entries.length === 1, `${key} 应恰好抓取一次`);
    const entry = entries[0];
    assert(entry.decodedBodySize === MODES[key].bytes, `${key} decodedBodySize=${entry.decodedBodySize}`);
    assert(entry.encodedBodySize === MODES[key].bytes, `${key} encodedBodySize=${entry.encodedBodySize}`);
    assert(entry.transferSize >= MODES[key].bytes, `${key} transferSize=${entry.transferSize} 异常`);
  }
  return 'decodedBodySize / encodedBodySize 分别为 1024 / 2048 / 4096';
});

const passed = results.filter((r) => r.passed).length;
const failed = results.length - passed;
summaryEl.innerHTML = failed === 0
  ? `<span class="ok-text">全部 ${results.length} 项通过 ✓</span>`
  : `<span class="bad-text">${failed} 项失败 / 共 ${results.length} 项</span>`;
window.__TEST_RESULT__ = { passed, failed, total: results.length, results };
