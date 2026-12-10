# 印章透明度裁切双色底纹（浏览器前端实现 + 真实验证）

在浏览器中用**印章蒙版的 alpha 通道**裁切一条「左红右蓝」双色底纹：

- 半透明处：**保留原底纹 RGB**（黑色印章不参与混色、不把红/蓝压暗），alpha 等于印章相应 alpha（公开样例 α=0.5 → 实测字节 **128**，与 128 相差 0，满足「至多 1」）；
- 完全透明处：输出 **RGBA 四通道全部清零** `(0,0,0,0)`；
- 印章可随指针/键盘拖动换位置，所有帧都由**不可变的原始底纹画布**重新合成，「还原原图」可逐字节恢复；
- 覆盖 **37×17 及更大画幅**的同一轮合成；**合成脚本从画布读回 CPU 的像素字节预算为 0**（源码审计 + 运行时探针双重证明），输出由**独立下游采样器** `getImageData` 逐像素核对。

> 全部输入均为代码生成的合成像素；只访问 `127.0.0.1`；不联网安装依赖、不访问外部目标、不读取凭据、不上传任何数据。

## 公开样例（题面随附）

- 输入：底纹左红右蓝，黑色蒙版覆盖除两端外的区域且 `alpha=0.5`。
- 期望：两端 RGBA 全零；内部保留原红或原蓝；alpha 与 128 相差至多 1。
- 本仓库在 Headless Chrome 158 上的**实测逐像素结果**（`tests/.last-report.json`）：
  - 两端列 `x∈{0,1,35,36}`、`y∈[0,17)` 共 68 个像素全部 `[0,0,0,0]`；
  - 内部 561 个覆盖像素 alpha 分布为 `{"128":561}`，探针：
    - 红区 `(10,8)` → `[255,0,0,128]`，`(17,16)`（红/蓝分界左）→ `[255,0,0,128]`；
    - 蓝区 `(18,0)`（分界右）→ `[0,0,255,128]`，`(30,12)` → `[0,0,255,128]`。
  - 即比题面容差更严格：RGB 完全等于原色、alpha 精确等于 128。

## 快速开始

需要 Node ≥ 22（本仓库开发/验证使用 Node v24.15.0；内置静态服务器与模型测试在 Node 20 也可运行，CDP 浏览器运行器使用 Node 22+ 的全局 `WebSocket`）和一个本机 Chrome/Chromium/Edge（自动化测试用；手动浏览任意现代浏览器均可）。**无需 `npm install`，零第三方依赖。**

```bash
# 方式 A：用内置 Node 静态服务器（默认 8123，MIME 已正确配置）
npm run serve
# 浏览器打开：
#   应用入口：      http://127.0.0.1:8123/index.html
#   自动化测试页：  http://127.0.0.1:8123/tests/browser-tests.html

# 方式 B：用 Python 静态服务
python3 -m http.server 8123
# 然后打开同样的地址
```

应用内可：拖动黄色虚线印章框（或聚焦画布后用方向键，Shift+方向键为 10px）；切换 37×17 / 74×34 / … / 1920×882 预设或自定义画幅；调 X/Y、蒙版宽高、alpha（0–255）；点击「下游采样核对」当场逐像素验证；「还原原图」显示未被改写的底纹；「复位公开样例」回到 37×17 初始夹具。底衬切换（棋盘格/浅/深）只影响 CSS 显示，不触碰画布像素。

## 一键核验

```bash
npm test            # = node --test 运行全部：模型 / 静态审计 / 截图冒烟 / 真实 Chrome E2E
# 或
npm run verify      # bash tools/verify.sh：静态审计 CLI + Node 模型测试 + Chrome E2E
# 单独运行：
npm run test:model  # 14 个纯模型/蒙版字节测试（node:test）
npm run test:audit  # 3 个源码级零读回审计测试
npm run test:browser# 启动 CDP 驱动的无头 Chrome，打印 33 项浏览器用例与性能表
```

`npm run test:browser` 会自动：在随机端口启动 `tools/serve.mjs` → 启动本机 Chrome（`CHROME_BIN` 可指定二进制）→ 经 CDP 等待测试页写出 `window.__TEST_REPORT__` → 把完整 JSON 写到 `tests/.last-report.json` 并以退出码反映成败。

最近一次完整运行（本机 macOS、HeadlessChrome/158.0.0.0、`--disable-gpu` 软件光栅；命令 `node --test tests/model.test.mjs tests/static-audit.test.mjs tests/screenshot.test.mjs tests/browser.e2e.test.mjs`）结果：

- Node 层 **19/19** 顶层测试通过（14 模型 + 3 源码审计 + 1 截图冒烟 + 1 个 CDP E2E 包装）；CDP E2E 内部的浏览器用例 **33/33** 通过；
- 读回预算：合成阶段 **0 次调用 / 0 字节**（160 轮画幅×拖动轮次累计）；下游采样 66 次、44,332,364 字节（含各画幅全帧与性能采样，全部归因 `downstream`）；
- 性能（`tests/.last-report.json` 中 dedicated 浏览器套件运行的实测值；每轮 `setStamp` 合成派发的批均时；无头软件光栅，计时随机器负载有波动，用例内置宽松上限断言）：

| 画幅 | 像素数 | 轮数 | 合成平均/轮 | p95 | 最大 | 下游全帧 getImageData |
|---|---:|---:|---:|---:|---:|---:|
| 37×17 | 629 | 120 | 0.053 ms | 0.10 ms | 5.6 ms | 0.2 ms / 2,516 B |
| 128×64 | 8,192 | 80 | 0.534 ms | 0.10 ms | 12.1 ms | 19.1 ms / 32,768 B |
| 1920×882 | 1,693,440 | 40 | 0.595 ms | 0.10 ms | 11.8 ms | 33.4 ms / 6,773,760 B |
| 3840×1764 | 6,773,760 | 20 | 27.76 ms | 27.4 ms | 41.3 ms | 114.4 ms / 27,095,040 B |

> Canvas2D 的 `drawImage` 调用由浏览器管线延后光栅化，因此表中「合成平均」是合成脚本自身的同步派发成本；真实像素正确性由下游 `getImageData` 全帧核对兜底（见各 `verify` 行，例如 1920×882 全帧 1,693,440 像素 mismatch=0）。在带 GPU 的普通桌面浏览器中拖动会更轻快。

## 架构与「零读回」如何保证

```
src/model.js               纯规格模型（无 DOM）：场景几何、原色、裁切公式、期望 RGBA
src/mask.js                用 typed array 精确构造黑色蒙版 RGBA 字节（putImageData 上传）
src/compositor.js          合成引擎（唯一渲染路径）：
                             1) drawImage 不可变底纹离屏画布（左红 #ff0000 / 右蓝 #0000ff）
                             2) globalCompositeOperation='destination-in'
                                drawImage(印章蒙版, stamp.x, stamp.y)  ← 用印章 alpha 裁切
                             3) 复位合成状态
                           全程没有 getImageData / readPixels / toDataURL / toBlob
src/readback-meter.js      运行时探针：包装所有画布读回 API，按 phase 记账
                           （'synthesis' / 'downstream' / 'unattributed'）
src/downstream-sampler.js  独立下游方：getImageData 读成品画布，按 model 逐像素比对
src/app.js                 index.html 的交互控制器（拖动/键盘/控件/还原/核对），暴露 window.__stampApp
src/styles.css            深色工作台 UI、像素化放大、棋盘透明底衬
index.html                 浏览器入口（静态服务器打开）
tests/browser-tests.html   人工/自动测试页（含真实 index.html iframe 集成）
tests/browser-tests.js     33 项浏览器用例 + JSON 报告
tests/model.test.mjs       14 个 Node 纯模型测试
tests/static-audit.test.mjs 3 个源码审计测试（合成模块禁止读回调用）
tests/screenshot.test.mjs  真实 Chrome 截图冒烟（产出 tests/.app-preview.png）
tests/browser.e2e.test.mjs 经 CDP 跑浏览器套件的 node:test 包装
tools/serve.mjs            零依赖静态服务器（正确 JS MIME、路径穿越防护）
tools/browser-harness.mjs  Chrome 发现 + 静态服务 + CDP 客户端 + 报告提取
tools/run-browser-tests.mjs 浏览器测试 CLI（打印明细，退出码即结果）
tools/static-audit.mjs     源码读回审计 CLI
tools/verify.sh            一键核验脚本
```

语义要点：`destination-in` 保留目标（底纹）的直线 RGB，并以源（黑色印章）alpha 缩放目标 alpha；印章色本身不影响结果。对不透明底纹，输出 alpha 即印章 alpha 的 8 位量化值——Chrome 实测对 alpha 扫掠 `1,2,3,64,127,128,129,200,254,255` 全部逐字节精确还原，RGB 始终为 `(255,0,0)` 或 `(0,0,255)`。

### 外部如何独立复核（不依赖本仓库测试代码）

1. 启动 `npm run serve`，用任意 Playwright/Puppeteer/CDP 或手工打开 `http://127.0.0.1:8123/index.html`；
2. 在页面里调用 `window.__stampApp`（API 见下）驱动轮次，或直接操作画布；
3. 由**你自己的下游脚本**对 `#stamp-stage` 执行 `getImageData`（或 CDP `Runtime.evaluate`）采样，按 `src/model.js` 的公式核对；
4. 若要统计合成脚本读回字节，可在页面加载前包装 `CanvasRenderingContext2D.prototype.getImageData`、`WebGLRenderingContext.prototype.readPixels` 等；本应用合成路径不会触发它们（应用内 HUD 与 `getReadbackStats()` 也实时显示 `synthesis.bytes === 0`）。

`window.__stampApp`：`getScene()`、`setSize(w,h)`、`setStamp({x,y,w,h,alphaByte})`、`resetFixture()`、`restoreOriginal()`、`showComposite()`、`verifyNow()`、`getReadbackStats()`、`canvas`、`version`。

## 测试覆盖清单（正常 + 边界，均为真实像素断言）

- **公开样例**：37×17 两端全零；内部红/蓝精确、alpha=128；探针与 alpha 直方图留证。
- **画幅族（同一代码路径）**：37×17、38×17、37×18、64×32、128×64、256×128、512×224、1024×448、1920×882，每幅全帧逐像素 `mismatch=0`。
- **边界**：alpha=0 整幅清零；alpha=255 全覆盖等于原图（容差 0）；印章完全移出右缘；部分超出左缘/上缘的交集裁切；alpha 全字节扫掠；1×1、2×17、37×1 极小画幅。
- **拖动与确定性**：8 个位置（含负值、远移出框）逐帧核对；同位置重复渲染字节一致；移动前后同一探针从 `[255,0,0,128]` 变为 `[0,0,0,0]`。
- **原图可还原**：`renderOriginal` 输出与不可变底纹离屏画布 `samplesEqual`，`verifyOriginal` 通过，随后可重新裁切。
- **零读回预算**：160 轮跨画幅拖动/重设，运行时探针记录合成阶段 0 calls/0 bytes；源码正则审计合成模块无读回 API；浏览器内 `fetch` 源码复跑审计。
- **真实应用集成**（测试页 iframe 内的 `index.html`）：启动即样例场景；应用自身计账合成 0/0；派发真实 `PointerEvent` 序列把印章拖到 `(10,1)` 并通过逐像素核对；方向键 `X 10→11`；还原原图核对、复位样例、切换 74×34。
- **性能**：四档画幅多轮计时 + 下游采样计时（见上表）。
- **截图冒烟**：真实 Chrome 渲染入口并产出 PNG（人工可查看 `tests/.app-preview.png`）。

## 手工核验步骤（无自动化时）

1. `npm run serve`（或 `python3 -m http.server 8123`）；
2. 打开 `http://127.0.0.1:8123/index.html`：应看到放大的左红右蓝条带，中间半透明、左右两端为棋盘格（全透明），黄色虚线框标示印章；HUD「合成路径读回 0 B」；
3. 点击「下游采样核对当前输出」：应显示绿色「核对通过」，629 像素、0 不一致、覆盖区 alpha 128–128；
4. 拖动印章到任意位置（或用方向键），画面随动；再点核对仍通过；
5. 点「还原原图」：条带变为完全不透明的纯红/纯蓝（无棋盘透出），核对显示「原图逐像素比对」通过；点「返回裁切合成」恢复；
6. 把 alpha 滑块拉到 0：整幅消失（棋盘格）；拉到 255 且把蒙版宽高调到覆盖全画布：显示与原图一致；
7. 打开 `http://127.0.0.1:8123/tests/browser-tests.html`：页面内表格应全绿，顶部汇总 `33/33 通过`。

## 环境与排错

- 自动化需要本机存在 Chrome/Chromium/Edge；找不到时设置 `CHROME_BIN=/path/to/browser`。CDP 客户端使用 Node 20+ 内置 `WebSocket`，无需安装 playwright/puppeteer。
- 服务器默认端口 8123；`npm run serve -- 9000` 不适用（脚本直接读 `argv[2]`），可用 `node tools/serve.mjs 9000` 或 `python3 -m http.server 9000`。
- 无头运行使用独立 `--user-data-dir=.chrome-profile-test/`（已 gitignore），不会触碰你的浏览器配置与凭据。
- 所有测试只使用合成颜色与几何输入，无任何外部网络请求（Chrome 启动参数含 `--disable-background-networking` 等）。
