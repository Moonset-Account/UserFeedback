// web/export.worker.js — 浏览器模块 Worker：
// 接收完整合成图，在工作线程内完成 公开投影 → FDC1 编码 → UTF-8 统计 →
// 外泄扫描 → 导出自检，只把可公开的包文本与统计回传主线程。
// 主线程随后用 Blob 触发下载；内部字段在 worker 流水线中即被剥离。
import { exportGraph } from '../src/export-core.js';

self.onmessage = (event) => {
  const message = event.data || {};
  if (message.type !== 'export') return;

  try {
    const result = exportGraph(message.graph, {
      budgetLimit: Number.isFinite(message.budgetLimit) ? message.budgetLimit : null,
    });
    self.postMessage({
      type: 'export-result',
      requestId: message.requestId || null,
      ok: true,
      result: {
        text: result.text,
        bytes: result.bytes,
        stats: result.stats,
        leaks: result.leaks,
        budget: result.budget,
      },
    });
  } catch (err) {
    self.postMessage({
      type: 'export-error',
      requestId: message.requestId || null,
      ok: false,
      error: err && err.message ? err.message : String(err),
    });
  }
};
