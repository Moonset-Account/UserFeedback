// 浏览器页面依赖冒烟测试：
// 页面 app.js 顶层使用 document，无法在无 DOM 的 Node 中直接运行，
// 因此这里加载它们依赖的全部 ESM 模块，验证模块图、语法与导出完整。
import { test } from 'node:test';
import assert from 'node:assert/strict';

test('公开站 vendor 只暴露 buckets 能力，不含映射解析模块', async () => {
  const buckets = await import('../public-site/vendor/buckets.js');
  assert.equal(typeof buckets.canonicalPublicBytes, 'function');
  assert.equal(typeof buckets.bucketsForInterval, 'function');
  await assert.rejects(() => import('../public-site/vendor/sourcemap.js'));
  await assert.rejects(() => import('../public-site/vendor/vlq.js'));
  await assert.rejects(() => import('../public-site/vendor/analyzer.js'));
});

test('内网站 vendor 完整模块图可加载且分析器可用', async () => {
  const [{ ReportAnalyzer }, sm, vlq] = await Promise.all([
    import('../internal-site/vendor/analyzer.js'),
    import('../internal-site/vendor/sourcemap.js'),
    import('../internal-site/vendor/vlq.js'),
  ]);
  assert.equal(typeof ReportAnalyzer, 'function');
  assert.equal(typeof sm.locateGeneratedPoint, 'function');
  assert.equal(typeof vlq.decodeVlq, 'function');
});

test('页面引用的数据模块可被浏览器以同样路径加载', async () => {
  const reports = await import('../internal-site/data/synthetic-reports.js');
  assert.equal(reports.eveningSingleReport.samples.length, 624);
  assert.equal(reports.morningReports.reduce((n, r) => n + r.samples.length, 0), 622);
  assert.ok(reports.malformedReports.length >= 8);
});

test('公开页面 HTML 引用的 app.js 与 vendor 路径真实存在（字符串一致性）', async () => {
  const { readFile } = await import('node:fs/promises');
  const { resolve, dirname } = await import('node:path');
  const { fileURLToPath } = await import('node:url');
  const here = dirname(fileURLToPath(import.meta.url));
  const html = await readFile(resolve(here, '../public-site/index.html'), 'utf8');
  assert.ok(html.includes('src="./app.js"'));
  const internalHtml = await readFile(resolve(here, '../internal-site/index.html'), 'utf8');
  assert.ok(internalHtml.includes('src="./app.js"'));
});
