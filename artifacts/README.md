# artifacts/

本目录存放由 `npm run artifacts`（`node scripts/build-artifacts.mjs`）生成的真实核验产物，
生成过程只使用固定合成输入，不访问网络：

- `history-32.rsg` —— 题面主场景 32 笔矩形命令的 RSG1 独立存档，确定性体积 **427 B**
  （头部 11 B + 32 × 13 B 记录），上限 24 KiB（24 576 B）。
- `history-45-overlap.rsg` —— 45 笔蛇形部分重叠场景的 RSG1 存档，确定性体积 **596 B**
  （11 B + 45 × 13 B）。
- `size-report.json` —— 体积/占用率/压缩比/交叠统计/落盘往返像素失配/渲染与编码耗时报告。

生成脚本会把 `.rsg` 落盘后读回、`decodeArchive` 解码，并用解码命令在同一确定性底层笔迹上
重放，与原场景逐像素比对（失配必须为 0），任一不达标则进程退出码为 1。

在仅交付源码的工作区中，这些文件可随时由 `npm run verify`（先跑测试再生成产物）重新生成；
`tests/checks.js` 中的体积与往返断言不依赖本目录文件，`npm test` 即可独立完成核验。
