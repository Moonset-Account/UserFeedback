# 设备密度 PNG 选择与私有 tEXt 剥离 — 本地验证工程

## 背景（题面要点，不改写）

- 浏览器按设备密度在两份**公开 PNG**（1x / 2x）之间自行选择。
- 内部打样也有同名的一倍和二倍图，颜色刻意相同，但文件里含私有文本块（印工批号）。
- 公开页往返两代发布时肉眼正确，但网络拿到的二倍图偶尔仍带印工批号。
- 要求：
  1. 公开页实际选中的 PNG 必须保留对应版的物理像素尺寸、色值和 `pHYs` 密度；
  2. 选中资源的所有私有 `tEXt` 块必须消失（本工程一并处理同族的 `zTXt` / `iTXt`）；
  3. 每次冷开一个确定密度的页面，图像正文响应限一份，不能把两套图都传完再决定。

全部输入均为本目录下脚本合成的 PNG；服务只绑定 `127.0.0.1`，不联网安装、不访问外部目标、
不读取凭据、不上传任何内容。

## 目录结构

| 路径 | 作用 |
| --- | --- |
| `pngtool.py` | 纯标准库 PNG 读写：chunk/CRC 校验、`pHYs`、五种扫描线滤镜解码、像素比对 |
| `build_fixtures.py` | 合成两代修订（`rev-a` / `rev-b`）的内部 1x/2x 打样图与边界样例，写入 `internal/`（不对外服务） |
| `publish.py` | 发布清洗器：剥离全部文本类 chunk，保留 IHDR/IDAT/pHYs/gAMA，并回读校验尺寸、密度、像素逐字节不变 |
| `make_site.py` | 生成静态公开页（标准 `srcset` 的 `1x`/`2x` 描述符，浏览器自行选择） |
| `server.py` | 本地静态服务器（`127.0.0.1` 随机端口，`Cache-Control: no-store`，带请求计数） |
| `browser.py` | 无头 Chrome 冷开运行器（全新临时 profile + `--force-device-scale-factor` + `--dump-dom`） |
| `run_tests.py` | 三层测试套件总入口 |
| `internal/` | 合成内部打样（含私有批号），**不在服务根目录内** |
| `site/` | 服务根目录：清洗后的公开 PNG 与 HTML |

## 运行方式

需要 Python 3.10+（仅标准库）与本机 Google Chrome / Chromium。

### 一条命令完成全部核验

```bash
python3 run_tests.py
```

该命令依次执行：合成打样 → 清洗发布 → 生成页面 → 三层断言（结构 / HTTP / 浏览器冷开矩阵）。

### 手动浏览器核验

```bash
python3 server.py
# 终端会打印形如 http://127.0.0.1:<端口>/index.html 的入口
```

打开入口后进入 `rev-a.html` 或 `rev-b.html`，页面上会回显当前 `devicePixelRatio` 与
浏览器实际选中的 `currentSrc`。在系统显示设置里切换缩放（或用 DevTools 的设备像素比模拟）
可观察 1x / 2x 选择变化。服务器响应始终带 `no-store`，刷新即冷开。

## 测试覆盖（真实断言，非模拟）

### 第一层：PNG 结构与清洗（`FixtureStructureTests` / `SanitizationTests`）

- 内部 1x 与 2x 使用同一组 RGB 色值，物理尺寸分别为 48×48 与 96×96；
- 内部文件确实带 `Print-Batch-No` 等私有文本块（证明测试针对真实风险而非空断言）；
- 内部 `pHYs`：1x = 72 DPI、2x = 144 DPI（单位：像素/米）；
- 公开资产不含任何 `tEXt` / `zTXt` / `iTXt`，文件字节中也搜不到批号字符串；
- 公开资产的 IHDR 尺寸、`pHYs` 密度、解码后像素与内部源**逐字节一致**；非文本辅助块 `gAMA` 保留；
- 边界样例：
  - `clean.png`：本无文本块，重复发布结果字节稳定（幂等）；
  - `all-text-types.png`：三种文本块（含 Unicode `iTXt`、压缩 `zTXt`）全部被剥离，尺寸/密度/像素保留；
  - `text-before-phys.png`：文本块位于 `pHYs` 之前的排序边界，剥离后 IHDR→pHYs 顺序完整；
  - `anisotropic.png`：横纵密度不同（120×96 DPI）的 `pHYs` 原样保留；
- 所有读回均经过 CRC 校验，损坏文件会直接报错。

### 第二层：真实 HTTP 响应（`HttpServingTests`）

- PNG 响应 `Content-Type: image/png` 且带 `Cache-Control: no-store`；
- 通过 HTTP 拿到的正文与磁盘公开文件 SHA-256 完全一致；
- 网络正文中不存在 `tEXt`/`zTXt`/`iTXt` 标记与批号，但保留 `pHYs`、`IDAT`；
- HTML 只引用 `site/assets` 下公开资源，不出现 `internal` 路径或批号；
- 不存在资源返回真实 404。

### 第三层：无头 Chrome 冷开（`BrowserColdLoadTests`）

每轮使用**全新临时 user-data-dir** 且服务器禁缓存，等价冷开；矩阵覆盖两代修订 × DPR
`1.0 / 1.5 / 2.0 / 3.0`：

| DPR | 期望选中 | naturalWidth |
| --- | --- | --- |
| 1.0 | `proof@1x.png` | 48 |
| 1.5 | `proof@2x.png` | 96 |
| 2.0 | `proof@2x.png` | 96 |
| 3.0（边界：无更高候选） | `proof@2x.png` | 96 |

断言内容：

- 页面记录的 `currentSrc`、`naturalWidth/Height`、`complete` 与期望密度一致；
- 服务器请求日志中**每次冷开恰好 1 个 `.png` 正文请求**，未选中的密度从不发起请求；
- 两代修订互不串台（rev-a 冷开不会请求 rev-b 资源，反之亦然）；
- 浏览器实际拿到的响应体与磁盘公开文件哈希一致，且不含该修订批号。

## 设计说明：为什么用 `srcset` 密度描述符

```html
<img src="assets/rev-a/proof@1x.png"
     srcset="assets/rev-a/proof@1x.png 1x,
             assets/rev-a/proof@2x.png 2x"
     width="48" height="48">
```

资源选择由浏览器在发请求前依据 `devicePixelRatio` 完成，没有“两套图都下载再决定”的 JS 路径；
`src` 保留 1x 作为禁用 srcset 时的兜底。这正是“图像正文响应限一份”可在服务器日志里验证的原因。

## 数据最小化与安全边界

- 私有元数据在**发布环节**即被物理删除，而不是靠前端隐藏；公开目录里不存在含批号的文件。
- `internal/` 位于服务根目录 `site/` 之外，HTTP 无法访问。
- 无任何外部 URL、第三方依赖、分析或上报代码；favicon 使用内联 `data:` URI，避免额外请求干扰计数。
- 本工程只验证防御性数据最小化（剥离元数据、单资源选择），不包含、也不测试任何漏洞利用或绕过手法。
