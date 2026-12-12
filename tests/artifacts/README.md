# 测试产物目录

`npm test`（`node tests/verify.mjs`）运行后会在此生成：

- `*-cold-*.png` / `*-wide-*.png` / `*-fold-*.png` / `boundary-*.png` / `drag-*.png`：真实无头浏览器中 `#readingWindow` 的截图证据；
- `verification-report.json`：逐项检查结果、网络封面响应明细、服务端实际发送字节、浏览器路径。

这些产物已在 `.gitignore` 中忽略，不属于源码。
