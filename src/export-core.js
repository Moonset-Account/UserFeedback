// src/export-core.js
// Worker 导出流水线（纯函数，浏览器 Worker 与 Node 测试共用）：
//   完整图 -> 公开投影（剥离内部字段）-> FDC1 紧凑编码 -> UTF-8 字节统计
//          -> 包文本外泄扫描 -> 结构化结果
// 不触碰 DOM、不依赖网络，因此可在 node:test 风格的本地测试中直接验证。

import { encodePackage, decodePackage, utf8Bytes, graphStats } from './protocol.js';
import { toPublicGraph, scanPackageText, findDeniedKeys } from './redact.js';

/**
 * 执行完整最小化导出。
 * @param {object} fullGraph 含内部字段的完整合成图
 * @returns {{
 *   text: string, bytes: number, publicGraph: object, stats: object,
 *   leaks: Array, deniedKeys: string[], budget: {limit:number|null, ok:boolean}
 * }}
 */
export function exportGraph(fullGraph, { budgetLimit = null } = {}) {
  const publicGraph = toPublicGraph(fullGraph);
  const deniedKeys = findDeniedKeys(publicGraph);
  if (deniedKeys.length > 0) {
    // 投影后仍有禁字段属于编程错误，直接失败，绝不让它进入编码。
    throw new Error(`公开投影仍含内部字段：${deniedKeys.join(', ')}`);
  }

  const text = encodePackage(publicGraph);
  const bytes = utf8Bytes(text);
  const leaks = scanPackageText(text, fullGraph);
  const stats = graphStats(publicGraph);

  // 立即解码一次，确保写出的包自洽可读（导出侧自检）。
  const reread = decodePackage(text);
  if (reread.entries.length !== publicGraph.entries.length) {
    throw new Error('导出自检失败：读回入口数不一致');
  }

  return {
    text,
    bytes,
    publicGraph,
    stats,
    leaks,
    deniedKeys,
    budget: {
      limit: budgetLimit,
      ok: budgetLimit === null ? true : bytes <= budgetLimit,
    },
  };
}

/** 仅解码并做关系读回校验，供 UI “读回校验”与测试共用。 */
export function readBackPackage(text) {
  const graph = decodePackage(text);
  const stats = graphStats(graph);
  return { graph, stats };
}
