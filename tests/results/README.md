# 测试报告输出目录

`node tests/run-cdp.mjs` 会在此写入：

- `cdp-browser-report.json`：浏览器内 16 个用例的完整结果与性能数据
- `cdp-trusted-report.json`：CDP 可信鼠标/键盘核验公开样例的结果

`npx playwright test` 会在此写入 `playwright-results.json`（如配置可用）。

本目录不包含任何手工编造的结果；报告只由真实浏览器运行生成。
