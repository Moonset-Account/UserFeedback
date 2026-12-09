// 同构场景核心：题面固定规则，不依赖 Worker / DOM，可同时被页面与 Node 测试引用。

export const INPUT_MIN = 24;
export const INPUT_MAX = 37;

// 三套处理脚本的正文体量（字节），与 tools/generate-modes.mjs 严格一致。
export const MODES = Object.freeze({
  contour: Object.freeze({ key: 'contour', label: '轮廓', bytes: 1024, script: 'contour.mjs', marker: 'CONTOUR' }),
  tone: Object.freeze({ key: 'tone', label: '色阶', bytes: 2048, script: 'tone.mjs', marker: 'TONE' }),
  screen: Object.freeze({ key: 'screen', label: '网版', bytes: 4096, script: 'screen.mjs', marker: 'SCREEN' }),
});

export const ALL_MODE_KEYS = Object.freeze(['contour', 'tone', 'screen']);

export class ScenarioError extends Error {
  constructor(message) {
    super(message);
    this.name = 'ScenarioError';
  }
}

export function assertModes(modes) {
  if (!Array.isArray(modes) || modes.length === 0) {
    throw new ScenarioError('至少要打开一种模式。');
  }
  for (const key of modes) {
    if (!MODES[key]) {
      throw new ScenarioError(`未知模式：${String(key)}`);
    }
  }
  if (new Set(modes).size !== modes.length) {
    throw new ScenarioError('模式列表中存在重复项。');
  }
}

export function assertInputCount(count) {
  if (!Number.isInteger(count) || count < INPUT_MIN || count > INPUT_MAX) {
    throw new ScenarioError(`输入数量必须是 ${INPUT_MIN}–${INPUT_MAX} 之间的整数，收到：${String(count)}`);
  }
}

// 合成输入：仅使用本地确定性数据，不读取任何外部资源。
export function buildInputs(count) {
  assertInputCount(count);
  return Array.from({ length: count }, (_, index) => ({
    id: index + 1,
    value: `synthetic-input-${index + 1}`,
  }));
}

// 线程按当前打开模式应当收到的脚本正文总量（字节）。
export function expectedModeBytes(modes) {
  assertModes(modes);
  return modes.reduce((sum, key) => sum + MODES[key].bytes, 0);
}

// 反模式基线：每个全新线程静态拉走全部三套脚本。
export function eagerBaselineBytes(threadCount) {
  const allBytes = ALL_MODE_KEYS.reduce((sum, key) => sum + MODES[key].bytes, 0);
  return allBytes * threadCount;
}

// 汇总 Worker 上报的 Resource Timing 条目，只统计 modes 目录下三套处理脚本。
export function summarizeResources(entries) {
  const perScript = {};
  for (const key of ALL_MODE_KEYS) {
    perScript[MODES[key].script] = [];
  }
  for (const entry of entries) {
    if (typeof entry.name !== 'string') continue;
    const fileName = entry.name.split('/').pop().split('?')[0];
    if (!perScript[fileName]) continue;
    perScript[fileName].push({
      name: entry.name,
      transferSize: entry.transferSize ?? 0,
      encodedBodySize: entry.encodedBodySize ?? 0,
      decodedBodySize: entry.decodedBodySize ?? 0,
      duration: entry.duration ?? 0,
    });
  }
  return perScript;
}

export function loadedModeKeys(summary) {
  return ALL_MODE_KEYS.filter((key) => summary[MODES[key].script].length > 0);
}
