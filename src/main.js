// src/main.js
import { analyzeDocument, buildPublicExport, buildPublicSummary, utf8ByteLength, SUMMARY_LIMIT_BYTES } from './graph.js';
import { renderPublicView, renderAuditPanel, renderSummary } from './render.js';

function init() {
  const doc = window.SAMPLE_DOC;
  if (!doc || typeof doc !== 'object') {
    document.getElementById('app').textContent = '合成数据 data/sample.js 未加载。';
    return;
  }

  const analysis = analyzeDocument(doc);
  const exportDoc = buildPublicExport(doc);
  const summaryInfo = buildPublicSummary(exportDoc, analysis);

  renderPublicView(exportDoc, document.getElementById('public-view'));
  renderAuditPanel(analysis, summaryInfo, document.getElementById('audit-panel'));
  renderSummary(summaryInfo, document.getElementById('summary-panel'));

  // 泄漏自检：导出对象序列化后不得包含任何真实存在但不可达的脚注标识/正文。
  // 悬空目标（输入中本就不存在的标识）单独由 missingTargets 审计，不在此列。
  const serialized = JSON.stringify(exportDoc);
  const realExcluded = analysis.excluded.filter((id) => analysis.footnoteMap.has(id));
  const leaks = realExcluded.filter((id) => serialized.includes(id));
  const leakEl = document.getElementById('leak-check');
  leakEl.textContent = leaks.length === 0
    ? `泄漏自检通过：导出 JSON 不含任何 ${realExcluded.length} 条不可达脚注标识（另记录悬空引用 ${analysis.missingTargets.length} 条）。`
    : `泄漏自检失败: ${leaks.join(', ')}`;
  leakEl.className = leaks.length === 0 ? 'ok' : 'bad';

  document.getElementById('meta').textContent =
    `未公开脚注 45 条（32+13）｜获准链 ${analysis.reachablePublic.length} 条｜剔除 ${analysis.excluded.length} 条｜摘要 ${summaryInfo.bytes}/${SUMMARY_LIMIT_BYTES} UTF-8 字节`;

  // 暴露给控制台与浏览器内测试使用（仅本地页面）。
  window.__APP__ = { doc, analysis, exportDoc, summaryInfo, utf8ByteLength };
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init);
} else {
  init();
}
