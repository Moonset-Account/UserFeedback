// 走读结果核验：浏览器“页面自检”面板与 Node 测试共用同一套检查项，
// 避免页面演示与自动化测试各说各话。

import { PACKAGE_SPECS, BUDGET_MAX_BYTES, getPackageSpec } from './i18n-package-manifest.mjs';
import { evaluateBudget } from './i18n-runtime.mjs';
import { MIN_LABEL_COUNT, MAX_LABEL_COUNT } from './label-stream.mjs';

// 题面规定的六条路由事实（含来源包）。
export const ROUTING_TABLE = [
  { hall: 'h1', key: 'a', expectedPackageId: 'fr-CA.supplement', fact: '第一间的 a 来自共用补充包（h1 旧主包无 a）' },
  { hall: 'h2', key: 'a', expectedPackageId: 'fr-CA.hall2.main', fact: '第二间的 a 在新版主包已有翻译，厅主包优先' },
  { hall: 'h1', key: 'b', expectedPackageId: 'fr-CA.hall1.main', fact: '第一间的 b 一直取自主包' },
  { hall: 'h2', key: 'b', expectedPackageId: 'fr-CA.hall2.main', fact: '第二间的 b 一直取自主包' },
  { hall: 'h1', key: 'c', expectedPackageId: 'fr-CA.common', fact: 'c 一直取自通用包' },
  { hall: 'h2', key: 'c', expectedPackageId: 'fr-CA.common', fact: 'c 一直取自通用包' }
];

export function collectWalkChecks({ runtime, labels, results }) {
  const checks = [];
  const add = (name, pass, detail = '') => checks.push({ name, pass: Boolean(pass), detail: String(detail) });

  const byLabelId = new Map(results.map((result) => [result.labelId, result]));
  const summary = (() => {
    const halls = new Set(labels.map((l) => l.hall));
    return { count: labels.length, halls: [...halls] };
  })();

  add(
    `展签数量在题面区间 ${MIN_LABEL_COUNT}–${MAX_LABEL_COUNT}（实际 ${summary.count}）`,
    summary.count >= MIN_LABEL_COUNT && summary.count <= MAX_LABEL_COUNT
  );
  add('交错流同时包含第一、第二两间展厅', summary.halls.includes('h1') && summary.halls.includes('h2'),
    `展厅=${summary.halls.join(', ')}`);

  const missing = results.filter((r) => r.missing || !r.text);
  add(`全部 ${results.length} 张展签都读到本厅译文（无缺失）`, missing.length === 0,
    missing.length ? `缺失：${missing.map((r) => r.labelId).join(', ')}` : '');

  for (const row of ROUTING_TABLE) {
    const sample = labels.find((label) => label.hall === row.hall && label.key === row.key);
    const result = sample ? byLabelId.get(sample.id) : null;
    const expectedText = getPackageSpec(row.expectedPackageId).messages[row.key];
    const pass = Boolean(
      result &&
      !result.missing &&
      result.sourcePackageId === row.expectedPackageId &&
      result.text === expectedText
    );
    add(
      `${row.hall} 的「${row.key}」→ ${getPackageSpec(row.expectedPackageId).title}`,
      pass,
      pass ? row.fact : `期望来源=${row.expectedPackageId}，实际=${result?.sourcePackageId ?? '无'}；期望文本="${expectedText}"，实际="${result?.text ?? ''}"`
    );
  }

  const frSpecs = PACKAGE_SPECS.filter((spec) => spec.lang === 'fr-CA');
  const declaredBytes = frSpecs.reduce((sum, spec) => sum + spec.targetBytes, 0);
  add(`法语四包声明正文合计恰为 ${BUDGET_MAX_BYTES} 字节`, declaredBytes === BUDGET_MAX_BYTES,
    `${frSpecs.map((s) => `${s.id}=${s.targetBytes}`).join(' + ')} = ${declaredBytes}`);

  add('运行时计量的实际脚本正文合计为 2176 字节', runtime.totalBodyBytes === BUDGET_MAX_BYTES,
    `totalBodyBytes=${runtime.totalBodyBytes}`);

  const budget = evaluateBudget(runtime.totalBodyBytes);
  add('冷页面走过两厅满足“最多 2176 字节”', budget.ok, budget.summary);

  const hits = new Map();
  for (const entry of runtime.requestLog) hits.set(entry.id, (hits.get(entry.id) ?? 0) + 1);
  const eachOnce = frSpecs.every((spec) => hits.get(spec.id) === 1) && runtime.requestLog.length === frSpecs.length;
  add('四个法语包各自只传输一次（共享包去重、切厅不重拉）', eachOnce,
    [...hits.entries()].map(([id, count]) => `${id}×${count}`).join('；'));

  const deHits = runtime.requestLog.filter((entry) => entry.id === 'de.main' || entry.lang === 'de');
  add('从未打开的德语展：零德语脚本请求', deHits.length === 0,
    deHits.length ? deHits.map((e) => e.file).join(', ') : 'requestLog 中无 de');

  const allPass = checks.every((check) => check.pass);
  return { checks, allPass, budget };
}
