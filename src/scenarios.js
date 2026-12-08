// 题面要求的全部核验场景定义与一次性汇总。

import {
  SCRIPT_FORWARD_32,
  SCRIPT_MIXED_32,
  SCRIPT_BACKWARD_32,
  SCRIPT_WRAP_SEAM,
  SCRIPT_MIXED_45,
  describeScript,
} from './scripts.js';
import { runReplay, createDecoder } from './replay.js';
import {
  TEXTURE_SIZE,
  TEXTURE_COUNT,
  PEAK_LIMIT_TEXTURES,
  PERF_BUDGET_MS_45,
} from './config.js';

export const SCENARIO_DEFS = [
  {
    id: 'replay-32-forward',
    title: '32 步前进回放（题面主场景）',
    script: SCRIPT_FORWARD_32,
    promptRequirement: '32 步回放每步按实际颜色检查；峰值不超过三张',
  },
  {
    id: 'replay-32-mixed',
    title: '32 步混合回放（含回退与环绕）',
    script: SCRIPT_MIXED_32,
    promptRequirement: '32 步内混合方向同样逐帧核色',
  },
  {
    id: 'rollback-32',
    title: '回退回放（32 步连续反向）',
    script: SCRIPT_BACKWARD_32,
    promptRequirement: '回退同样计入',
  },
  {
    id: 'wrap-seam',
    title: '环绕边界回放（7↔0 接缝）',
    script: SCRIPT_WRAP_SEAM,
    promptRequirement: '环绕同样计入',
  },
  {
    id: 'replay-45-mixed',
    title: '45 步混合回放（长序列）',
    script: SCRIPT_MIXED_45,
    promptRequirement: '45 步回放同样计入',
  },
];

// frameRenderer(from, dir, p) -> 真实/软件 ImageData
export function runAllScenarios(frameRenderer, options = {}) {
  const decode = options.decode ?? createDecoder();
  const samples = options.samples ?? undefined;
  const scenarioReports = SCENARIO_DEFS.map((def) => {
    const report = runReplay(def.script, frameRenderer, { decode, samples });
    const desc = describeScript(def.script);
    return {
      id: def.id,
      title: def.title,
      promptRequirement: def.promptRequirement,
      script: def.script,
      scriptInfo: desc,
      startPos: report.startPos,
      endPos: report.endPos,
      actionCount: report.actionCount,
      samplesPerStep: report.samplesPerStep,
      peakStepArea: report.peakStepArea,
      peakStepTextures: Number(report.peakStepTextures.toFixed(4)),
      peakFrameArea: report.peakFrameArea,
      peakFrameTextures: Number(report.peakFrameTextures.toFixed(4)),
      limitTextures: PEAK_LIMIT_TEXTURES,
      limitArea: report.limitArea,
      leakTotal: report.leakTotal,
      noLeaks: report.noLeaks,
      invariantHold: report.invariantHold,
      pass: report.pass,
      legacyCumulativeArea: report.legacyCumulativeArea,
      legacyCumulativeTextures: Number(report.legacyCumulativeTextures.toFixed(4)),
      coveredTextures: report.coveredTextures,
      defectReachedEight: report.defectReachedEight,
      durationMs: report.durationMs,
      // 保留逐步明细供 UI 表格与测试使用
      steps: report.steps.map((s) => ({
        index: s.index,
        action: s.action,
        from: s.from,
        endPos: s.endPos,
        involvedIds: s.involvedIds,
        stepArea: s.stepArea,
        stepTextures: Number(s.stepTextures.toFixed(4)),
        peakFrameTextures: Number(s.peakFrameTextures.toFixed(4)),
        leakCount: s.leakCount,
      })),
    };
  });

  const maxPeakStepTextures = Math.max(...scenarioReports.map((s) => s.peakStepTextures));
  const maxPeakFrameTextures = Math.max(...scenarioReports.map((s) => s.peakFrameTextures));
  const maxLegacyTextures = Math.max(...scenarioReports.map((s) => s.legacyCumulativeTextures));
  const allPass = scenarioReports.every((s) => s.pass);
  const legacyControlReproduced = scenarioReports
    .filter((s) => s.id === 'replay-32-forward' || s.id === 'replay-45-mixed')
    .every((s) => s.defectReachedEight);
  const perf45 = scenarioReports.find((s) => s.id === 'replay-45-mixed');
  const perfPass = !perf45 || perf45.durationMs <= PERF_BUDGET_MS_45;

  return {
    schema: 'texture-preview-activity-audit/v1',
    generatedAt: new Date().toISOString(),
    spec: {
      textureSize: TEXTURE_SIZE,
      textureCount: TEXTURE_COUNT,
      textureArea: TEXTURE_SIZE * TEXTURE_SIZE,
      windowSize: 2,
      limitTextures: PEAK_LIMIT_TEXTURES,
      samplesPerStep: options.samples ?? 9,
    },
    scenarios: scenarioReports,
    control: {
      // 题面缺陷复现对照：32 步前进的累计式解码必须达到八张。
      legacy32Textures: scenarioReports.find((s) => s.id === 'replay-32-forward').legacyCumulativeTextures,
      legacy45Textures: scenarioReports.find((s) => s.id === 'replay-45-mixed').legacyCumulativeTextures,
      defectReproduced: legacyControlReproduced,
    },
    summary: {
      allPass,
      scenarioCount: scenarioReports.length,
      passedCount: scenarioReports.filter((s) => s.pass).length,
      maxPeakStepTextures: Number(maxPeakStepTextures.toFixed(4)),
      maxPeakFrameTextures: Number(maxPeakFrameTextures.toFixed(4)),
      maxLegacyCumulativeTextures: Number(maxLegacyTextures.toFixed(4)),
      legacyControlReproduced,
      perf45Ms: perf45 ? perf45.durationMs : null,
      perfBudgetMs45: PERF_BUDGET_MS_45,
      perfPass,
    },
  };
}
