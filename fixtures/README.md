# fixtures/ 说明（全部为合成输入）

| 文件 | 来源 | 含义 |
|---|---|---|
| `customer-sample-7057.json` | `node tools/make-leaky-sample.js` 生成 | 题面证据：客户下载的旧格式样例，**严格 7057 字节**；内嵌 `sourceMap.sourcesContent`，可读出内部校准原文（标记 `CALIB_ORIGINAL_TEXT_MARKER_a7f3c9e2_7057` 与中文校准段落）。它是防御性扫描的**阳性对照**，证明泄漏真实存在、扫描规则有牙齿。 |
| `real-browser-stack.buildA.json` / `.txt` | `node tools/capture-stack.js` 调本机 headless Chrome 打开 `/web/capture-a.html` 生成 | 构建 A 的**真实 Chrome V8 堆栈**（演示链路 + 列探针），含 Chrome 实测列约定与 buildId。 |
| `real-browser-stack.buildB.json` / `.txt` | 同上，构建 B | 构建 B（行号漂移后）的真实 Chrome 堆栈。 |

说明：

- 这些文件都不是从外部站点获取的；堆栈由仓库内 `src/build-*` 合成单元经
  `tools/build.js` 构建出的 `dist/app.build*.js` 在真实浏览器/Node V8 中执行产生。
- 若尚未运行捕获，`real-browser-stack.build*.json` 可能不存在；此时
  `tests/run-tests.js` 的 G7 用例自动 SKIP，而 G3–G5 会用同一构建产物在
  Node 内置 V8 中实时产生真实堆栈完成全部双包映射与列预言机断言，不依赖这些文件。
- `customer-sample-7057.json` 可随时用生成器确定性重建（填充字段用于把字节数校准到 7057）。
