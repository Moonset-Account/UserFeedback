/**
 * 标尺模块 · 第一版（合成故障发行）
 * ------------------------------------------------------------
 * 本文件由本地静态服务器以 HTTP 200 + `text/javascript` 正常下发，
 * 网络层“能下载”；但模块在顶层求值阶段主动抛出带标记的错误，
 * 动态 import() 会以该求值错误 reject —— 精确复现题面所述
 * “第一版资源能下载却在求值时报错”。
 *
 * 这是 ONLY 合成输入：错误标记 RULER_V1_EVAL_FAILURE 供测试与 UI 核验，
 * 不涉及任何真实业务、凭据或外部目标。
 */

export const RULER_MODULE_NAME = 'ruler';
export const RULER_VERSION = '1.0.0';
export const RULER_EXPORT_ID = 'ruler-module@1.0.0+synth-uid49679';

const RULER_V1_EVAL_FAILURE_MARKER = 'RULER_V1_EVAL_FAILURE';

// 顶层求值即失败：下面的导出在真实故障中也不会被任何调用方取得。
throw new Error(
  `${RULER_V1_EVAL_FAILURE_MARKER}: ruler v1 module evaluation failed at top level ` +
    '(synthetic: resource downloaded with HTTP 200, evaluation threw)'
);
