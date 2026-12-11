// 静态服务冒烟核验：请求入口与全部本地资源，断言 200 且包含关键标记。
// 用法：node scripts/check-http.mjs [baseUrl]   默认 http://127.0.0.1:8123
const base = (process.argv[2] || process.env.BASE_URL || 'http://127.0.0.1:8123').replace(/\/$/, '');

const checks = [
  { path: '/', mustInclude: ['印版曝光并集', 'js/app.js'] },
  { path: '/index.html', mustInclude: ['sample-total', 'js/app.js'] },
  { path: '/tests.html', mustInclude: ['test-results', 'js/tests-page.js'] },
  { path: '/assets/favicon.svg', mustInclude: ['<svg'] },
  { path: '/css/styles.css', mustInclude: ['.test-row'] },
  { path: '/js/app.js', mustInclude: ['runTwoRounds', 'executeRound'] },
  { path: '/js/tests-page.js', mustInclude: ['__TEST_RESULTS__'] },
  { path: '/js/core/interval.js', mustInclude: ['mergeIntervals', 'intervalsFromEvents'] },
  { path: '/js/core/scenarios.js', mustInclude: ['other/window', 'ROUND_TWO_EVENTS'] },
  { path: '/js/timeline/recorder.js', mustInclude: ['exposure/window', 'clearMeasures'] },
  { path: '/js/test/harness.js', mustInclude: ['runSuites'] },
  { path: '/js/test/suites.js', mustInclude: ['A1', 'D3'] },
  { path: '/js/test/fake-perf.js', mustInclude: ['FakePerformance'] },
  { path: '/PROBLEM.md', mustInclude: ['整场10毫秒'] },
  { path: '/README.md', mustInclude: ['./serve.sh'] },
];

let failures = 0;
for (const c of checks) {
  try {
    const res = await fetch(base + c.path, { redirect: 'manual' });
    const text = await res.text();
    const missing = c.mustInclude.filter((marker) => marker && !text.includes(marker));
    const ok = res.status === 200 && missing.length === 0 && text.length > 0;
    if (!ok) failures += 1;
    console.log(
      `${ok ? 'OK  ' : 'BAD '} ${String(res.status).padEnd(3)} ${c.path}  ${text.length}B` +
        (missing.length ? `  缺少标记: ${missing.join(', ')}` : ''),
    );
  } catch (err) {
    failures += 1;
    console.log(`BAD  --- ${c.path}  请求失败: ${err?.message ?? err}`);
  }
}

if (failures > 0) {
  console.error(`\nHTTP 核验失败：${failures} 个资源/标记不满足。请先运行 ./serve.sh`);
  process.exit(1);
}
console.log(`\nHTTP 核验通过：${checks.length} 个入口与资源全部可访问且内容正确（${base}）。`);
