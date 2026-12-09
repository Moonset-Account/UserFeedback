# 校准组件 × 同名单位模块：单运行时去重与顺序隔离

本仓库是对下面这道前端题面的完整实现（独立空工作区、纯合成输入、仅访问 localhost、零第三方依赖、不联网安装）。

> 两个独立发布的校准组件在浏览器里引入同名的单位模块，甲组件显示公制，乙组件显示英制，共用的运行时只有 1536 字节。现在两个组件并排打开，网络中却出现了两份公共运行时。希望任意一个组件先进入时都显示它自己的单位和本版编号，第二个组件加入也不能把先前的单位换掉。从全新页面到两个组件可见，公共脚本响应正文合计最多 1536 字节，停用的第三个组件不应发出模块请求。

---

## 1. 结论：题面每条要求如何被满足

| 题面要求 | 实现方式 | 真实核验证据（本机已执行） |
| --- | --- | --- |
| 甲=公制、乙=英制，并排显示 | `components/jia-metric`（`mm`，v1.4.2）与 `components/yi-imperial`（`in`，v2.0.7）各为独立 ES 模块，渲染校准面板与换算表 | CDP 断言两面板的 `data-unit-system`、主读数 `25.400 mm` / `1.0000 in`、版本 `v1.4.2` / `v2.0.7` |
| 同名单位模块只保留**一份**公共运行时 | `index.html` 用 import map 把裸模块名 `"units"` 唯一映射到 `./shared/units.js`；两个组件都 `import … from 'units'`。浏览器模块图按 URL 去重，整页只请求、只求值一次 | 5 个场景的 CDP `Network.requestWillBeSent` 中 `/shared/units.js` 均恰好 **1 次** |
| 公共脚本响应正文合计 ≤ **1536 字节** | 唯一公共脚本 `shared/units.js` 实际 **1412 字节**（UTF-8，含注释），无其他 `shared/` 脚本 | `wc -c`、Node 单测、CDP `Content-Length: 1412`、ResourceTiming `encodedBodySize: 1412` 四方一致；断言 `1412 ≤ 1536` |
| 任意组件先进入都显示**它自己的单位和本版编号** | 每个组件用自己的配置调用 `createUnitContext(...)`，上下文绑定 `id/system/unit/version` 并被 `Object.freeze`；运行时**没有**全局“当前单位”可被改写 | `?order=b,a` 场景：DOM 顺序与注册顺序为 乙→甲，乙仍为英制 v2.0.7、甲仍为公制 v1.4.2；加载后延时 500ms 复读主读数不变 |
| 第二个组件加入不能换掉先前单位 | 状态按组件 id 隔离在各自闭包上下文 + 运行时注册表；不存在 `setCurrentUnit` 之类的全局可变入口 | `tests/units.test.mjs` 的“上下文隔离”用例（先建英制、后建公制，先到者读数仍为 `1.0000 in`）；浏览器反向顺序场景 |
| 停用的第三组件**不发出模块请求** | 丙组件 `components/bing-disabled`（v0.3.0）存在且有效，但默认激活列表只有 `a,b`；编排器只在解析到 `?include=c` / `?components=…,c` 时才执行其 `import()`（源码里的 `import()` 字符串不会触发请求） | 默认、反向、仅乙三个场景 CDP 过滤 `components/bing-disabled/` 请求数均为 **0**；`?include=c` 时恰好 1 个 200 请求并渲染 `2.540 cm / 1.0000 in` |
| 提供可用本地 HTTP 静态服务的浏览器入口 | `npm run serve`（零依赖 Node 服务器，默认 `http://127.0.0.1:8123/`，端口占用自动顺延）；也可用 `python3 -m http.server 8123` | `tests/server.test.mjs` 覆盖 MIME/Content-Length/`no-store`/404/路径穿越与 CLI 冒烟，全部通过 |
| 真实的正常与边界测试、运行与核验说明 | `tests/` 下 3 个测试文件（Node 内置 runner）+ `scripts/verify.mjs`（系统 Chrome + CDP，零依赖） | 最近一次全量运行：**9/9 Node 测试通过**；浏览器套件 **86/86 项断言通过**，报告见 `test-results/browser-report.json`，截图见 `docs/preview-default.png` |

> 对照夹具 `examples/legacy/index.html` 故意复现题面的原始故障：甲、乙各自打包一份同名运行时副本（`units-jia.js` 934B、`units-yi.js` 935B），网络中出现 **2 个**运行时请求、正文合计 **1869B > 1536**。核验器会断言该缺陷确实被观测到（2 份不同 URL），用来证明网络计数断言有检出能力，而不是“永远通过”的摆设。

---

## 2. 架构与关键设计

```
浏览器页面 index.html
├─ <script type="importmap">  { "imports": { "units": "./shared/units.js" } }
├─ app/demo.js                 宿主编排器：解析场景参数 → 按序动态 import 组件 → 挂载 → 渲染页脚审计
├─ app/styles.css              并排卡片布局（窄屏自动堆叠）
│
├─ shared/units.js             ★ 唯一公共单位运行时（1412B ≤ 1536B，单例模块）
│      · 长度因子表 mm/cm/m/km/in/ft/yd/mi（1 in = 0.0254 m）
│      · createUnitContext(cfg) → 冻结的、绑定本组件 unit/version 的上下文
│      · convert / format / read；注册表 listContexts() / runtimeStats()
│      · 不导出任何全局“当前单位”状态
│
├─ components/jia-metric/index.js      甲（独立发布）：import 'units'，metric / mm / v1.4.2
├─ components/yi-imperial/index.js    乙（独立发布）：import 'units'，imperial / in / v2.0.7
└─ components/bing-disabled/index.js   丙（停用第三组件）：mixed / v0.3.0，默认不被 import

examples/legacy/               缺陷对照夹具（旧拓扑：两份打包副本 + 两个历史组件 + 页面）
scripts/serve.mjs              零依赖静态服务器（库 + CLI）
scripts/verify.mjs             CDP 浏览器核验器（可导出 runVerification）
tests/                         units.test.mjs / server.test.mjs / browser.test.mjs
test-results/browser-report.json  最近一次浏览器核验的完整机器可读报告
docs/preview-default.png       默认场景真实 Chrome 截图
```

两个层面的去重与隔离缺一不可：

1. **网络去重（解决“两份公共运行时”）**：两个组件源码里写的是同一个裸模块名 `units`，由宿主 import map 解析到同一个 URL `/shared/units.js`。ES 模块规范保证同一页面内同一 URL 只抓取、只求值一次；组件自身不再内联运行时副本。
2. **状态隔离（解决“后加入者换掉先前单位”）**：即使运行时只有一个实例，也不能用一个全局 `currentUnit` 让后加载的组件 `setUnit()` 覆盖前者。本实现把“当前显示什么单位、是哪个版本”做成每个组件私有的冻结上下文；共享运行时只提供无状态换算能力和只读注册表。组件进入顺序只会改变注册表中的 id 顺序（页脚可见），永远不会改变任何已挂载面板。

页面页脚的审计条与 `window.__CAL_DEMO__.snapshot()` 暴露了同一组事实（请求数、`encodedBodySize`、注册顺序、各面板数据），可供人工或外部核验脚本读取。

---

## 3. 快速开始（本地 HTTP，仅 localhost）

环境：Node.js ≥ 22（开发与核验本机为 Node `v24.15.0`），或任意静态文件服务器 + 现代浏览器（Chrome/Edge 89+、Firefox 108+、Safari 16.4+ 均支持 import map）。**不需要 `npm install`**（全部脚本只用 Node 内置模块；浏览器核验直接驱动本机 Chrome）。

```bash
# 方式一（推荐）：仓库自带零依赖静态服务器
npm run serve
# 然后浏览器打开（端口被占用时会自动顺延，并打印实际地址）：
#   http://127.0.0.1:8123/index.html

# 方式二：Python 静态服务器
npm run serve:python        # 等价于 python3 -m http.server 8123 --bind 127.0.0.1
# 或：python3 -m http.server 8123
```

> 必须通过 `http://` 访问；直接双击 `index.html`（`file://`）时浏览器会因模块 CORS 策略拒绝 ES 模块。

### 场景入口（也可点击页面顶部的胶囊链接）

| URL | 场景 | 预期 |
| --- | --- | --- |
| `/index.html` | 默认：甲先、乙后，丙停用 | 左甲 `公制 v1.4.2 / 25.400 mm`，右乙 `英制 v2.0.7 / 1.0000 in`；页脚“核验通过”；Network 中 `/shared/units.js` 仅 1 条、1412B；无 `bing-disabled` 请求 |
| `/index.html?order=b,a` | 反向进入（边界/顺序无关） | 左乙先渲染英制，右甲后渲染公制；两者数值与版本不变；注册顺序 `yi-imperial → jia-metric`；丙仍无请求 |
| `/index.html?components=b` | 只有乙进入（边界） | 仅乙面板；运行时仍只 1 次请求；丙无请求 |
| `/index.html?include=c` | 显式启用停用的丙（边界） | 三栏；丙模块恰好请求 1 次（200）并显示 `2.540 cm = 1.0000 in`、`v0.3.0`；公共运行时仍只有 1 次 |
| `/examples/legacy/index.html` | 缺陷对照（复现原始故障） | 2 份 `units-*.js` 请求（934B+935B=1869B），页面提示未去重 |

人工 Network 核验要点：DevTools → Network → 勾选 Disable cache（或用无痕窗口）→ 刷新默认页，按名称筛选 `units`，应只看到 **1 条** `units.js`，其响应体 1412 字节；筛选 `bing` 应为空。

---

## 4. 自动化测试与核验

```bash
npm test              # node --test tests/*.test.mjs
                      #   · units.test.mjs   运行时预算/换算/隔离/边界（6 项）
                      #   · server.test.mjs  静态服务器 HTTP 行为 + CLI 冒烟（2 项）
                      #   · browser.test.mjs  经 CDP 驱动系统 Chrome 的五场景 E2E（内含 86 项断言）

npm run test:unit     # 仅 Node 单测 + 服务器测试
npm run test:browser  # 独立 CDP 核验器：自动起服务器、自动发现 Chrome，
                      # 逐场景新建目标（全新模块图）、采集真实网络事件与页面快照，
                      # 打印 PASS/FAIL，并写 test-results/browser-report.json；失败退出码 1
```

浏览器核验器行为说明（`scripts/verify.mjs`）：

- 用内置 `WebSocket` 直连 Chrome DevTools Protocol（Node ≥ 22，无 Puppeteer/Playwright 依赖）；自动发现 Chrome：`CHROME_BIN` 环境变量 → macOS/ Linux 常见安装路径 → Playwright/Puppeteer 缓存目录 → PATH 上的 `google-chrome`。
- 每个场景新建浏览器目标并启用 `Network`/`Runtime`/`Page`，导航前开始记录 `requestWillBeSent` / `responseReceived`；等待 `window.__CAL_DEMO__.status === 'ready'` 后读取 `snapshot()`，并在 500ms 后复读主读数检查异步覆盖。
- 字节数采用三方对账：磁盘 `stat`/`readFileSync` 字节、CDP 响应头 `Content-Length`、页面 ResourceTiming `encodedBodySize`；服务器对所有响应发送 `Cache-Control: no-store`，保证“全新页面”真实回源。
- 只访问 `127.0.0.1` 临时端口与合成数据；不发起任何外部请求。

### 最近一次实际运行结果（本机真实执行，非推断）

- 时间：2026-12-09（报告 UTC `2026-12-09T14:51:19Z`）；Node `v24.15.0`；Chrome `158.0.8127.90`（`/Applications/Google Chrome.app`）。
- `node --test tests/*.test.mjs`：**tests 9 / pass 9 / fail 0**。
- 其中浏览器 E2E：**86 项断言全部通过**，覆盖 5 个场景；关键数字：`shared/units.js = 1412 B（预算 1536，余量 124）`；四个正式场景公共运行时请求数均为 1、Content-Length 均为 1412；默认/反向/仅乙场景丙请求数均为 0；对照页 2 份副本、合计 1869B 被正确识别。
- 机器可读明细：`test-results/browser-report.json`（每项检查的场景、名称、ok、detail）；视觉截图：`docs/preview-default.png`。

复现方式：在仓库根目录执行 `npm test`（或单独 `npm run test:browser`）。若环境无 Chrome，可设置 `CHROME_BIN` 指向任意 Chromium 内核浏览器；核验器不支持的环境会以明确错误退出，不会伪造通过。

---

## 5. 边界与健壮性处理

- **顺序边界**：`?order=b,a`（乙先）、`?components=b`（单一组件先进入）均实测；未知 key 会被记录到 `snapshot.config.unknown` 并忽略；空选择回退默认 `a,b`。
- **停用组件边界**：丙的源码与导出完整有效，默认零请求；显式启用后正常加载，且不改变公共运行时去重与预算。
- **数值边界**（单测）：`0` 值格式化、缺省基准 `0.0254 m`、`1e9 m → 1e12 mm`、未知单位经换算入口抛 `unknown unit`；`1 in = 25.4 mm`、`1 ft = 12 in` 的容差断言。
- **预算边界**：运行时文件 1412B，距硬上限 124B；预算常量同时在运行时导出（`RUNTIME_BUDGET_BYTES`）供页面审计与测试引用，避免数字漂移。
- **服务边界**：路径穿越请求被限制在根目录内（`safeJoin` 前缀校验）；缺失文件 404；`.js/.mjs` 一律以 `text/javascript; charset=utf-8` 提供；端口占用自动顺延。
- **布局边界**：≥980px 两栏（启用丙时三栏），窄屏自动堆叠；截图为 1280×900 无头 Chrome 实拍。

## 6. 约束与合规

- 仅使用合成的校准基准数据（如 `0.0254 m = 25.4 mm = 1 in`），无任何真实用户/凭据数据。
- 不联网安装依赖、不访问外部目标、不读取凭据、不上传任何内容；全部测试流量限于 `127.0.0.1`。
- 本仓库只做前端功能与性能（请求去重、响应字节预算、渲染顺序）验证，不包含任何漏洞利用、过滤绕过、入侵或规避内容；`examples/legacy/` 仅是展示“重复打包”这一性能/架构反模式的静态对照夹具。
