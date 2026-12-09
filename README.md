# PNG Credit 公开稿最小化工具（飞书原始题面的本地实现）

针对题面（原文见 [`PROBLEM.md`](PROBLEM.md)）的纯本地前端实现：

> 8×8 索引色 PNG（全透明 / 半透明 / 不透明三档 alpha，IDAT 分两段）；归档工具陆续写入
> `tEXt` 普通文字署名与压缩 `iTXt` 国际文字署名（含中文），另有不公开的 `Review` 批注。
> 公开稿只保留**最后生效的 Credit**（含中文署名），浏览器解码 RGBA 须与原稿**逐点相同**；
> 24 次修订的合成样本精确为 **927 字节**，公开稿长度必须恰好等于
> **不含文字块的同一原图长度 + 最后一条有效 Credit 块的序列化长度**；
> 历史署名与内部批注不得增加下载量。

本仓库不依赖任何第三方 npm 包、不联网安装、不访问外部站点、不上传任何文件。
所有处理都在浏览器或本机 Node/Python 进程内完成。

---

## 1. 目录结构

```
.
├── index.html                  # 浏览器入口（本地静态服务打开）
├── styles.css                  # 界面样式
├── PROBLEM.md                  # 飞书原始题面（原样保留）
├── package.json                # npm 脚本（无依赖）
├── src/
│   ├── png-credit.js           # 同构核心：PNG 块解析/CRC32/文字块解析/分类/字节级重组
│   ├── browser-canvas.js       # 浏览器 <img>+Canvas 解码与 RGBA 逐点比对
│   ├── sample-factory.js       # 兜底：浏览器内合成 927B 主样本（未跑生成器时开箱可用）
│   └── app.js                  # 页面交互、时间线、核验清单、预览、下载
├── tests/
│   ├── core.test.mjs           # Node 真实测试（node:test）：结构/927 契约/边界/篡改/性能
│   ├── reference-decode.mjs    # 独立 PNG 解码器（zlib  inflate + 反滤波 + PLTE/tRNS）
│   ├── browser-tests.html      # 浏览器测试页（Canvas 权威核验）
│   └── browser-tests.js        # 浏览器测试页脚本（与 Node 同契约 + Canvas 比对）
├── tools/
│   ├── generate-samples.py     # 确定性生成全部合成样例 + samples/manifest.json（仅标准库）
│   ├── verify-contract.mjs     # 端到端契约报告（尺寸账/泄漏扫描/独立解码器 RGBA）
│   ├── run-browser-tests.mjs  # CDP 驱动本机 headless Chrome 跑浏览器测试/主页冒烟
│   ├── run-checks.sh           # 一键全量核验（生成→Node 测试→契约→静态服务→Chrome）
│   └── serve.sh                # 启动 127.0.0.1 静态服务（默认 8123）
└── samples/                    # 运行生成器后出现（已随交付流程生成时亦在）
    ├── manifest.json
    ├── proof-24rev-927.png          # ★ 精确 927B：24 Credit + 3 Review + 两段 IDAT
    ├── sample-no-text.png            # 不含文字块的同一原图（base）
    ├── sample-single-credit.png      # 单条 tEXt Credit（幂等边界）
    ├── sample-review-after-credit.png# Credit 之后又写 Review
    ├── sample-itxt-uncompressed.png  # 未压缩中文 iTXt
    └── sample-lowercase-credit.png  # 小写 credit 关键字归一化边界
```

## 2. 环境要求

- Node.js ≥ 18（核心测试与契约脚本仅用内置 `node:test/zlib/crypto/fs`；开发机实测 v24.15.0）。
  其中 `tools/run-browser-tests.mjs` 的 CDP 驱动使用 Node 22+ 的全局 `WebSocket`/`fetch`
  （开发机 Node v24.15.0 实测通过）；Node 18/20 下可跳过该驱动，改用浏览器打开
  `tests/browser-tests.html` 人工核验。
- Python 3（开发机实测 3.11.6，仅标准库 `zlib/struct/json/hashlib`）。
- 可选：本机 Google Chrome / Chromium（用于 `tools/run-browser-tests.mjs` 的 headless 浏览器核验；缺失时该步自动 SKIP，不影响 Node 侧核验）。

## 3. 最快路径：一键全量核验

```bash
bash tools/run-checks.sh
```

该脚本依次执行：

1. `python3 tools/generate-samples.py` —— 生成 6 个合成 PNG 与 `samples/manifest.json`；主样本打印 `HERO_BYTES=927 TARGET=927 PAD=...`。
2. `node --test tests/core.test.mjs` —— 26 个真实测试（5 个套件，见第 6、10 节）。
3. `node tools/verify-contract.mjs` —— 逐样例打印 ✓/✗ 与尺寸账，失败时退出码非 0。
4. 在 `127.0.0.1:8123` 启动静态服务，用 headless Chrome 通过 CDP 打开
   `tests/browser-tests.html`（Canvas RGBA 核验）并对 `index.html` 做自动冒烟。

也可以分步执行：

```bash
python3 tools/generate-samples.py   # 或 npm run samples
npm test                            # 会先自动生成样例再跑 node --test
node tools/verify-contract.mjs      # 契约报告
bash tools/serve.sh 8123            # 仅启动静态服务
```

## 4. 浏览器入口（人工核验）

```bash
python3 -m http.server 8123 --bind 127.0.0.1
# 或 bash tools/serve.sh
```

然后打开：

- **工具入口**：<http://127.0.0.1:8123/>
  - 页面会自动载入 927 字节主样本并完成全部核验；
  - 可切换 5 个边界样例，或拖入/选择自己的 PNG（全程本地处理）；
  - 第 3 区显示尺寸公式、核验清单、原稿/公开稿/差异三张 Canvas 预览；
  - 点击“下载公开稿 PNG”得到 `proof-public.png`。
- **浏览器自动化测试页**：<http://127.0.0.1:8123/tests/browser-tests.html>
  - 页面内直接运行全部断言并把汇总写入 `#summary` 与 `<html data-browser-tests="pass|fail">`。

> 不要用 `file://` 直接双击 `index.html`：Chrome 会阻止 `fetch` 读取同目录样例。
> 若未运行生成器，页面会用内置 `src/sample-factory.js` 在浏览器内合成等价主样本兜底；
> 但完整测试页与 Node 测试以 Python 生成器落盘的确定性样例为准。

### 建议的人工闭环

1. 打开入口，确认清单全部 ✓，其中“浏览器解码 RGBA 逐点等同于原稿”显示
   `8×8 = 64 像素 / 256 个 RGBA 分量`（每像素 R/G/B/A 共 4 个分量；
   页面详情中的 `channelsCompared` 即 256，`mismatchedPixels` 必须为 0）。
2. 点击下载 `proof-public.png`。
3. 把下载文件通过“点击选择文件”重新载入：应显示仅剩 1 条 Credit、清单包含
   “唯一文字块即最后 Credit → 输出与输入逐字节相同（幂等）”等价结论，且下载字节不变。
4. 打开 `tests/browser-tests.html`，确认汇总为“全部通过”。

## 5. 927 字节样本是如何构造与核验的

- 图像部分（所有样例共用同一原图，像素字节完全一致）：
  - 签名 8 B；`IHDR` 25 B（8×8、bitDepth=8、colorType=3 索引色）；
  - `PLTE` 21 B（3 个调色板项）；`tRNS` 15 B（alpha = `[0, 128, 255]`，对应
    全透明/半透明/不透明三档）；
  - 72 B 原始扫描线（8 行 ×（1 个 filter 字节 + 8 个索引））经 zlib 压缩后
    **切成两段**放入两个 `IDAT` 块；`IEND` 12 B 位于所有文字块之后。
- 时间线（按写入顺序，共 27 个文字块）：
  - 第 1–11、13–23 次为 `tEXt`（关键字 `Credit`，紧凑修订码；第 23 条带长度校准填充）；
  - 第 12 次为压缩 `iTXt` 中文历史署名 `校样署名r12·林安`；
  - 第 24 次为压缩 `iTXt` 中文最终署名 `Credit：最终署名｜视觉组 林安（第24次生效）`，
    即**最后生效 Credit**；
  - 第 1、2、3 条 `Review` 批注（关键字 `Review`）穿插在第 3/12/18 次修订之后。
- **精确 927 的求解**：先以第 23 条 `tEXt` 文本尾部 0 个空格构造，得到固定长度 `S0`；
  因为 `tEXt` 不压缩，追加 `P = 927 - S0` 个 ASCII 空格使文件恰好 927 B
  （生成器在 `pad < 0` 时直接报错而不是产出错误夹具）。填充位于**会被删除的历史块**内，
  不进入公开稿。`manifest.json` 记录 `heroSizePadBytes`、每个块的偏移/长度/CRC 与
  每个样例的 sha256。
- **公开稿长度恒等式**（测试对每个样例断言）：

  ```
  public.length === baseWithoutText.length + lastCreditChunk.serializedLength
  ```

  其中“块长度”按 PNG 块在文件中的序列化长度计：`4(长度) + 4(类型) + data + 4(CRC) = 12 + dataLength`。
  主样本运行后 `tools/verify-contract.mjs` 会打印实际的
  `BASE_BYTES / LAST_CREDIT_CHUNK / EXPECTED_PUBLIC` 数值账。

- 重组策略（`src/png-credit.js`）：只做**删除**与原样拼接——
  保留签名、全部非文字块（含两段 IDAT）和选中的最后 Credit 整块字节；
  其余文字块（历史 Credit、Review、未知文字）全部移除；不重新压缩、不重算 CRC、
  不改变任何图像字节，因此任何合规 PNG 解码器得到的 RGBA 都与原稿一致。

## 6. 测试覆盖（真实断言，非占位）

`node --test tests/core.test.mjs` 覆盖：

- CRC-32 已知向量 `123456789 → 0xCBF43926`；关键字分类归一化。
- 主样本：长度 927 且与 manifest sha256 一致；块序列/两段 IDAT/IEND 居末/全部 CRC 有效；
  恰好 24 Credit + 3 Review；最后 Credit 为压缩中文 iTXt 且解压文案等于清单；
  尺寸公式与块序列 `IHDR,PLTE,tRNS,IDAT,IDAT,iTXt,IEND`；保留 Credit 与两段 IDAT
  逐字节相同；禁用串字节扫描与解码层扫描均无泄漏；
  **独立参考解码器**（自行 inflate + 五种反滤波 + PLTE/tRNS）下原稿 vs 公开稿
  64 像素 RGBA 零差异，且等于生成器期望 RGBA，alpha 集合恰为 `[0,128,255]`；
  公开稿二次最小化字节不变（幂等）。
- 边界样例：无文字（输出=输入）、单条 tEXt（逐字节不变）、Credit 后接 Review
  （仍选 Credit 且 Review 删除）、未压缩中文 iTXt、小写 `credit` 关键字。
- 防御性：非 PNG/过短/截断抛明确错误；篡改**将被删除的 Review** 末字节（CRC 失效）
  仍可正确重组且像素等价；篡改**保留的最后 Credit 载荷**或 IHDR 时拒绝生成；
  未知关键字文字块被白名单移除。
- 性能：927 B 样本 100 次平均重组 < 50 ms；2200 个文字块（2000 Credit + 200 Review）
  压力下 < 1 s 且正确选中最后 Credit。

`tests/browser-tests.html` 在真实浏览器中重复契约并增加：

- `Image + Canvas getImageData` 解码原稿与公开稿，对 64 像素 / 256 个 RGBA 分量
  逐点等同（题面的浏览器验收口径；页面输出 `channelsCompared=256`）；
- 浏览器侧 `DecompressionStream('deflate')` 解压 iTXt；
- 全部边界样例的 Canvas 像素比对；同样的篡改与性能用例。

`tools/run-browser-tests.mjs` 用 CDP 自动驱动 headless Chrome，轮询页面结果标记，
失败时打印页面日志并以退出码 1 结束；对 `index.html` 传入同一脚本可做主页冒烟
（等待 `body[data-verification="passed"]`）。

## 7. 安全与数据最小化说明

- 页面与脚本不包含任何外部 URL 资源引用（无 CDN/字体/统计脚本）；网络请求只有
  同源 `samples/*.png|json` 与本地 Blob URL。
- 用户选择的 PNG 只通过 `File.arrayBuffer()` 进入内存，处理结果仅用于本地 Canvas
  核验与 `Blob` 下载，没有任何上传/外发代码路径。
- 工具遵循数据最小化：公开稿只含图像必需块与最后一条 Credit；历史署名、Review
  批注、未知文字块一律不进入输出；并提供字节级 + 解码级双重泄漏扫描。
- 本实现只做本地前端功能与防御性数据校验（CRC/结构/截断/白名单），不包含、
  也不测试任何漏洞利用、过滤绕过或入侵规避内容。

## 8. 故障排查

- **`缺少 samples/manifest.json`**：先运行 `python3 tools/generate-samples.py`
  （或直接 `bash tools/run-checks.sh`）。
- **端口 8123 被占用**：`PORT=8231 bash tools/run-checks.sh` 或
  `python3 -m http.server 8231 --bind 127.0.0.1` 后访问对应端口。
- **浏览器测试显示 SKIP**：未在标准路径找到 Chrome/Chromium；可手动打开
  `http://127.0.0.1:8123/tests/browser-tests.html` 查看结果。
- **页面提示 manifest 加载失败**：请通过 `http://127.0.0.1` 而非 `file://` 打开；
  未生成样例时页面会自动使用浏览器内工厂兜底。
- **想核验自己的 PNG**：直接拖入页面即可。工具会按同一规则处理；若保留块 CRC
  错误或结构截断会明确拒绝输出，而不是生成可能损坏的文件。

## 9. 设计决策备注

- 关键字分类对 `Credit`/`Review` 做首尾空白与大小写归一（PNG 关键字规范本身大小写
  敏感，合成样例与归档工具使用规范写法 `Credit`/`Review`；归一化仅为防御性兼容）。
- 选中规则是“文件块顺序中最后一条可解析的 Credit”，因此即使 Review 或其他块写在
  最后，也不会误选。
- 重组保持块的原始相对顺序（选中的 Credit 留在其原位置，IEND 仍在最后），并原样
  复制整块字节，避免任何重编码差异。
- 合成样例是对题面陈述不变量的**确定性重建**，不是声称持有的真实飞书导出文件；
  所有测试断言都针对这些可复现的合成输入与本工具的真实输出。

## 10. 本机实测核验记录（2026-12-09）

在本工作区执行 `bash tools/run-checks.sh`（Node v24.15.0 / Python 3.11.6 /
HeadlessChrome 158.0.0.0，macOS）得到的真实结果：

- 生成器：`HERO_BYTES=927 TARGET=927 PAD=46`；
  `BASE_BYTES=143 LAST_CREDIT_CHUNK=94 EXPECTED_PUBLIC=237`。
  即公开稿 `proof-public` 口径长度 **237 B = 不含文字块原图 143 B + 最后 Credit 块 94 B**；
  相对 927 B 主样本删除 26 个历史/批注文字块共 **690 B**（23 条历史 Credit + 3 条 Review）。
- `node --test tests/core.test.mjs`：**26/26 通过**（5 个套件），含 927 契约、
  独立解码器 RGBA 零差异、三档 alpha、全部边界、7 项防御性篡改与性能用例。
- `node tools/verify-contract.mjs`：**38/38 项通过**，6 个样例的尺寸公式与像素比对全绿。
- headless Chrome 打开 `tests/browser-tests.html`：**42/42 检查通过**，其中
  “Canvas RGBA 256 分量（64 像素）逐点等同（原稿 vs 公开稿）”为 0 差异，
  浏览器解码 alpha 集合恰为 `[0, 128, 255]`。
- headless Chrome 打开 `index.html` 自动冒烟：核验清单 10 项全部 ✓
  （结构/CRC/长度公式/图像块逐字节保留/最后中文 Credit 解码/泄漏扫描/Canvas 像素/alpha 档位/文案一致）。
- 浏览器兜底工厂 `src/sample-factory.js` 另在 Node `CompressionStream` 下单独验证：
  独立生成的主样本同样精确 927 B，重组契约与 RGBA 等价成立（其压缩实现不同，
  末 Credit 块长度为 96 B、公开稿 239 B，公式仍严格成立）。

复现方式就是第 3 节的一条命令；`samples/` 中已保留本次由 Python 生成器产出并通过全部
核验的样例与 `manifest.json`，因此直接 `bash tools/serve.sh` 打开入口即可看到已核验的结果。
