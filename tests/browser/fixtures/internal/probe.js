/* 合成阳性对照探针（localhost 本地文件，非外部目标）。
   仅 tests/browser/runner.html 的“阳性对照组”会请求本文件，
   用于证明 Resource Timing 检测机制本身能真实捕获请求。
   脱敏成品 dist/paper-public-excerpt.html 绝不引用本文件。 */
window.__probeLoaded = true;
