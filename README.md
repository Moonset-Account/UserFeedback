# 校准仪机群 · WebAssembly 单次编译验证台

同一浏览器页打开几十台校准仪时，面板切换卡在 WebAssembly 编译上。本项目在独立空工作区内
用纯前端方式实现并验证解决方案：**同一二进制全页只实际编译一次；两代二进制混用，实际编译
合计上限为两次；每台仪器持有独立实例，切走再切回读数保持。**

仅使用合成输入与 `127.0.0.1` 本地服务，不联网安装、不访问外部目标、不读取凭据、不上传。

## 题面映射

| 题面要素 | 实现位置 |
| --- | --- |
| 两代计算单元，可写整数都叫 `g` | 两个 `.wasm` 均导出可变 i32 全局 `g` 及 `get_g`/`set_g` |
| 出厂读数 3 与 17 | `wasm/calibrator-gen1.wasm`（g=3）、`wasm/calibrator-gen2.wasm`（g=17） |
| 每台仪器读数属于自己的会话 | 每台一个 `WebAssembly.Instance`（`CalibratorSession`），共享编译产物但全局独立 |
| 同时有人读原值、有人改成 90 以上 | 控制台“模拟现场并发读写”；测试 `同页同时存在原值与 >=90 改值` |
| 首屏到最后一个面板立即辨认版本 | 每张卡片首屏即带 `G1`/`G2` 颜色徽章与侧边色条，无懒加载 |
| 切回去仍是各自读数 | 面板只做显隐/局部刷新，会话对象不销毁；有专门回归测试 |
| 一页 24–37 台 | `clampFleetSize` 夹取；测试覆盖 0/10/24/37/38/999/非法输入 |
| 同一二进制只编译一次；混用两代合计 ≤2 | `WasmEngine` 模块缓存 + in-flight Promise 合并 + 编译预算守卫（`CompilationBudgetError`） |

## 目录结构

```
workspace/
├── build/gen_wasm.py          # 无第三方工具链，按二进制规范手工生成两代 .wasm
├── wasm/
│   ├── calibrator-gen1.wasm   # 可变 i32 全局 g，初值 3
│   └── calibrator-gen2.wasm   # 可变 i32 全局 g，初值 17
├── src/
│   ├── wasm-engine.js         # 编译一次/缓存/预算守卫（浏览器与 Node 同构）
│   ├── calibrator.js          # 两代定义、会话、机群引导、加载缓存
│   └── app.js                 # 浏览器控制台（面板切换、事件流、现场模拟）
├── index.html / styles.css    # 浏览器入口
├── test/
│   ├── suite.js               # 同构断言套件（正常 + 边界，共 18 组）
│   ├── node-runner.js         # Node 运行器 + 朴素逐台编译性能对照
│   ├── browser-adapter.js     # 浏览器环境适配器（仅 fetch localhost）
│   └── browser.html           # 浏览器测试页（逻辑套件 + 5 组真实 DOM UI 测试）
└── server/serve.py            # 127.0.0.1 静态服务，显式 application/wasm MIME
```

## 构建 Wasm（无网络、无工具链）

```bash
python3 -I build/gen_wasm.py
```

生成 `wasm/calibrator-gen1.wasm` 与 `wasm/calibrator-gen2.wasm`。模块导出：

- `g`：可变 `i32` 全局（G1 初值 3，G2 初值 17）
- `get_g() -> i32`：读全局
- `set_g(v)`：写全局，遵循标准 WebAssembly `ToInt32` 与 i32 回绕语义

## 运行方式

### 1. 启动本地静态服务

```bash
python3 -I server/serve.py --port 8123
```

然后浏览器打开（仅 localhost）：

- 控制台入口：<http://127.0.0.1:8123/index.html>
- 浏览器测试页：<http://127.0.0.1:8123/test/browser.html>

### 2. Node 自动化测试（无需浏览器、无需联网）

```bash
node test/node-runner.js
```

预期结尾输出 `18/18 passed`，退出码 0；并打印 37 台规模下“缓存路径 2 次编译”与
“朴素路径 37 次编译”的耗时对照。

## 测试覆盖（真实正常与边界条件，无编造桩）

正常路径：

1. 两代二进制导出面（`g`/`get_g`/`set_g`）与出厂读数 3、17
2. `set_g`/`get_g` 往返（90、91、100、`INT32_MAX`），全局镜像一致
3. 0、负数、`INT32_MIN`、89 等非高位读数
4. 同代多实例共享 Module 但 `g` 互相独立；两代实例彼此独立
5. 同二进制并发请求只编译一次；两代混用恰好两次；缓存命中零编译
6. 24 台与 37 台整页引导：编译 2 次、实例化 N 次、每台会话独立
7. 切走再切回读数与写入历史保留；同页并发“原值 / ≥90 改值”共存

边界条件（真实 Wasm 语义，直接由生成的二进制执行）：

- i32 回绕：`2^31 → -2^31`、`2^32-1 → -1`、`2^32 → 0`、`2^32+3 → 3`
- `ToInt32`：`90.9 → 90`（向零截断，恰好达到高位阈值）、`-17.7 → -17`
- 非有限数：`NaN`、`±Infinity → 0`
- 安全整数极值：`MIN_SAFE_INTEGER → 0`、`MAX_SAFE_INTEGER → -1`
- 规模夹取：0/10 → 24，24/37 保持，38/999 → 37，非法字符串 → 24
- 第三个二进制身份触发 `CompilationBudgetError`，且失败不增加编译计数
- 非出厂初始值的实例被 `CalibratorSession` 拒绝

浏览器测试页额外执行 5 组真实 DOM 测试：首屏每张卡片（含最后一张）带版本徽章、
面板写入 123 后切走切回仍为 123 且编译数不增加、统计栏与 24/37 边界开机。

## 核验要点

- 控制台顶部“实际编译”恒为 `2/2`（两代各一次），“实例化”等于机群数量。
- 引擎事件流可见两次 `compilation-start`，之后全部为 `module-cache-hit` 与 `instantiation`。
- 任意卡片打开面板写入后切到其他面板再切回，读数与写入历史保持。
- 切换面板不会出现编译等待：模块在开机阶段已就绪，面板切换仅为 DOM 操作。

## 设计说明：为什么不会再卡在编译上

1. **模块与实例分离**：`WebAssembly.Module` 是编译产物，可被任意数量 `Instance` 复用；
   每台仪器只做廉价的 `instantiate(module)`，各自拥有独立的可变全局 `g`。
2. **请求合并**：`loadModule` 以二进制 URL 为键缓存 in-flight Promise，机群并发引导时
   同代 N 个请求只产生一次 `WebAssembly.compile`/`compileStreaming`。
3. **预算守卫**：引擎硬上限为 2 次实际编译，任何第三个二进制身份直接抛
   `CompilationBudgetError`，题面约束在代码层面不可被绕过。
4. **面板零编译**：面板切换不触碰编译路径，只读取已有会话，因此首屏之后的切换无编译停顿。
