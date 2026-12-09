# 浏览器录入回执 · 防御性数据最小化验证（纯本地）

仅使用**合成输入**与 **localhost** 静态服务实现的前端验证项目：浏览器表单允许外发“当前选中的公开选项及公开文本”，
公开回执必须让服务端按原顺序读回每个合法键值对，内部项计数为零；内部字段、禁用字段组（第一段 legend 豁免除外）、
未勾选项、空值、录入关闭项一律不得外发。

- 不联网安装、不访问外部目标、不读取凭据、不上传任何数据。
- “外发”全部在本机内存中模拟：序列化为 `application/x-www-form-urlencoded` 与 JSON，再由本地解析器按顺序读回。
- 不包含漏洞利用、过滤绕过、入侵或规避代码；源码中的样例值均为合成哨兵。

## 目录结构

```
workspace/
├── index.html                 # 浏览器入口（人工操作页）
├── css/app.css                # 样式
├── js/
│   ├── receipt-core.js        # 纯函数回执引擎（Node/浏览器共用，无 DOM 依赖）
│   ├── dom-collector.js       # 真实 DOM 控件收集器（与核心引擎同源规则）
│   ├── synthetic-data.js      # 确定性合成数据：32 组 / 45 组 / 边界夹具
│   └── app.js                 # 渲染、录入切换、数据集切换、本地模拟外发
├── tests/
│   ├── node/node-tests.mjs    # Node 核心测试（零依赖）
│   └── browser/
│       ├── test.html          # 浏览器测试入口
│       └── browser-tests.js   # 真实 DOM 测试（12 项）
├── package.json
└── README.md
```

## 一、启动本地静态服务（仅绑定 127.0.0.1）

在本目录执行其一：

```bash
python3 -m http.server 8123 --bind 127.0.0.1
# 或（Node 16+，npx 仅在本机已缓存时可用；推荐上面的 python）
npx --offline http-server -a 127.0.0.1 -p 8123 .
```

然后浏览器打开：

- 人工操作页：<http://127.0.0.1:8123/index.html>
- 浏览器测试页：<http://127.0.0.1:8123/tests/browser/test.html>

测试页会真实渲染 `fieldset[disabled]`、`legend`、`checkbox/radio/select/textarea` 后执行 12 项断言，
页面底部显示通过/失败，并把结果挂在 `window.__browserTestResult`。12 项覆盖：
边界夹具模型/DOM 一致性、五类抑制原因、载荷零泄漏、原生 disabled 级联与 legend 豁免、
32 组零泄漏与重复值、录入开关切换、45 组切换、32↔45 反复切换、urlencoded 往返、
模拟外发全链路、hidden 内部字段门禁。

> 必须通过 http 服务打开（ES Module 要求），不要用 `file://` 直接打开。

## 二、Node 核心测试

```bash
node tests/node/node-tests.mjs
# 或
npm run test:node
```

零第三方依赖，覆盖：

1. 边界夹具精确顺序断言（含重复值、空白、空值、内部字段、录入关闭、disabled fieldset、legend 豁免）。
2. 五类抑制原因齐全，且抑制明细**只记录键与原因、不记录被抑制的值**。
3. urlencoded 往返：服务端按原顺序读回，重复键、空格、`+ & = %`、中文、换行均无损。
4. JSON 回执格式校验、非法格式拒绝、内部项计数恒为零。
5. 32 组 / 45 组：每个内部哨兵在两种载荷中零泄漏；重复 checkbox 值成对保留；服务端读回逐键逐值一致。
6. 32 → 45 → 32 反复切换：同种子确定性一致、数据集互不串扰、重复值不少。
7. 全局录入关闭：公开键值对归零，内部字段仍然零泄漏；重新开启后恢复。
8. 朴素“全量收集”对照：缺陷实现会泄漏全部内部哨兵，本实现零泄漏（演示防护差异，非绕过技术）。
9. 性能：45 组数据 50 轮“收集 + 双序列化 + 读回”平均耗时断言低于 20ms/轮，并打印实测值。

## 三、人工核验要点（index.html）

1. 打开默认“边界夹具”，点击 **生成本地公开回执（模拟外发）**：
   - 面板显示 JSON 与 urlencoded 载荷、服务端读回一致性、内部哨兵泄漏扫描结果。
   - 抑制明细只出现键名与原因，不出现任何内部值。
2. 切换 **32 组字段 / 45 组字段**：观察重复值（每组两个同名同值的选中 checkbox）完整保留，
   最后一组位于 disabled fieldset，仅 legend 内获准输入进入回执。
3. 点击 **录入状态：开/关**：关闭后公开字段全部退出回执（键值对为 0），内部字段在任何状态下都不出现。
4. 打开 DevTools 控制台可检查 `window.__receiptApp.state.transmissions`，全部记录仅存于内存。

## 四、题面规则与实现位置对照

| 题面要求 | 实现位置 |
| --- | --- |
| 仅外发当前选中的公开选项与文本 | `js/receipt-core.js` `collectField` / `js/dom-collector.js` |
| 内部字段零外发，回执内部项计数为零 | `stats.internalItemsInReceipt = 0`，策略门禁先于值读取 |
| 禁用字段组第一段 legend 内有一个获准输入 | `synthetic-data.js` 的 `legendAllowed` 字段 + 真实 `<fieldset disabled><legend>` |
| 多选项可能有重复值、未勾选项、内部项 | 边界夹具 `e.checks` 与 32/45 组合成数据；重复值不去重、按序保留 |
| 服务端按原顺序读回每个合法键值对 | `encodeFormUrlEncoded` / `parseFormUrlEncoded` 往返测试 |
| 32 组切换录入状态再换 45 组，重复值不能少 | Node 第 3/6 组测试与浏览器测试 6/7/8/9 |
| 数据最小化 | 抑制结构仅 `{key, reason, kind, optionIndex?}`，永不保存被抑制的值 |

## 五、本地与合规边界

- 所有网络能力均未使用；无 `fetch`/`XHR`/`WebSocket`/外部 URL，无第三方包。
- 静态服务只绑定 `127.0.0.1`，数据不离开本机。
- 哨兵值（如 `INTERNAL_SENTINEL_G0_F90`）是合成标记，仅用于断言“未泄漏”，不代表真实凭据。
