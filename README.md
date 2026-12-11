# 展陈壳 · 两级同源预览（全屏有效权限合成样例）

一组讲解页与一组普通署名页同屏嵌入下一级同源预览，用来观察浏览器对
**全屏（fullscreen）权限策略**的实际判定：

- 有效全屏资格 = **祖先每一级都允许** 且 **本级允许**；
- 任意一层声明 `fullscreen 'none'`，其下所有文档的有效权限都恒为关闭，
  下级再怎么写 `allow="fullscreen"` 也无法重新开启；
- 两组同屏、次序互换、以及第二级不再申请权限时，最内层内页的签名文字都照常可见；
- 署名组实际获准全屏的文档数必须恒为 **0**。

所有页面、样式与脚本均为随题合成的本地样例，不含任何外部资源。

## 目录结构

```
server.mjs                 本地静态服务（仅监听 127.0.0.1，无第三方依赖）
package.json               npm 脚本入口
web/
  index.html               展陈壳：两组同屏 / 次序互换 / 二级声明开关
  group.html               二级组页（按 ?group= 与 ?mode= 渲染本级内页 iframe）
  shared/embed-config.js   分组、祖先声明、本级声明、签名文字的唯一事实来源
  shared/exhibit.js        同源 postMessage 与浏览器读数工具
  assets/shell.js|css      展陈壳逻辑与样式
  assets/group.js|css      二级组页逻辑与样式
  assets/leaf.css          内页样式
  previews/*.html          四个最内层内页（各自带签名文字）
  previews/leaf.js         内页：报告有效权限、真实用户手势下申请全屏
  labs/*.html              边界样例：祖先否决、祖先允许对照
tests/
  helpers/chrome.mjs       零依赖 Chrome DevTools Protocol 客户端
  config.test.mjs          配置与合取规则的单元测试（无需浏览器）
  server.test.mjs          静态服务、安全头、路径穿越防护测试
  cli.test.mjs             命令行入口 node server.mjs 冒烟测试
  browser.test.mjs         真实浏览器验收：4 种摆放 × 声明组合
  edge.test.mjs            真实浏览器边界：祖先否决、直接打开内页、非法参数、无外部请求
```

## 运行（浏览器入口）

```bash
node server.mjs            # 默认 http://127.0.0.1:4173/
node server.mjs --port=5000
PORT=5000 node server.mjs
```

用浏览器打开 <http://127.0.0.1:4173/> 即可。页面提供两个开关：

| 开关 | 取值 | 含义 |
| --- | --- | --- |
| 摆放次序 | 讲解组在左 / 次序互换 | 两组同屏，只改变渲染顺序 |
| 二级页权限声明 | 按声明嵌入 / 二级不再申请权限 | 后者让二级组页向内页 iframe 不写 `allow` 属性 |

每个内页卡片下方会显示该文档**由浏览器返回**的
`document.fullscreenEnabled` 与 `document.featurePolicy.allowsFeature('fullscreen')`，
页面底部汇总“实际获准全屏的文档数”。

## 运行测试

```bash
node --test tests/config.test.mjs tests/server.test.mjs   # 无需浏览器
node --test tests/browser.test.mjs tests/edge.test.mjs    # 需要本机 Chrome/Chromium
node --test tests/*.test.mjs                              # 全部
```

或使用 npm 脚本：

```bash
npm test                 # 全部（浏览器用例找不到 Chrome 时自动跳过并说明原因）
npm run test:structure   # 仅单元 + 服务测试
npm run test:browser     # 仅真实浏览器用例
```

浏览器用例会以无头模式启动本机 Chrome/Chromium，只访问本地
`http://127.0.0.1:<随机端口>`。若二进制不在常见路径，用 `CHROME_PATH`
指定，例如：

```bash
CHROME_PATH="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" npm test
```

## 可观察结果与核验方式

| 场景 | 期望 | 由谁验证 |
| --- | --- | --- |
| 讲解组内页（按声明嵌入） | 有效全屏 = 开启，可真实进入全屏 | `browser.test.mjs` |
| 署名组内页（即使自己声明需要全屏） | 有效全屏 = 关闭，`requestFullscreen()` 抛 `TypeError: Disallowed by permissions policy` | `browser.test.mjs`、`edge.test.mjs` |
| 两组同屏 / 次序互换 | 渲染顺序变化，权限结论不变 | `browser.test.mjs` |
| 第二级不再申请权限 | 祖先声明仍然生效；讲解组照常开启、署名组仍关闭；四页签名都可见 | `browser.test.mjs` |
| 祖先否决、本级允许 | 仍为关闭（合取规则） | `edge.test.mjs` + `labs/ancestor-veto.html` |
| 署名组获准全屏文档数 | 恒为 0 | 页面汇总条 + `browser.test.mjs` 断言 |
| 内页签名文字 | 全部内页均可见且非空 | 全部浏览器用例 |

手工核验：打开首页 → 依次切换两个开关 → 观察每张内页卡片下的读数与底部计数；
点击讲解组内页的“在本页申请全屏”应进入全屏，署名组按钮为禁用状态，
其读数始终为“有效全屏 关闭”。

## 实现要点

- **真实读数**：有效权限一律取自 `document.fullscreenEnabled` 与
  `document.featurePolicy.allowsFeature('fullscreen')`，不自行推断。
- **合取规则**：`web/shared/embed-config.js` 里祖先声明与本级声明分开存放；
  `expectedEffectiveFullscreen()` 只在两者都为允许时返回 `true`，测试用它校验页面读数。
- **消息最小化**：跨文档只交换 `exhibit:` 前缀的同源消息，校验
  `event.origin` 且 `event.source` 必须是直接父/子窗口；不传递凭据、不发送数据到外部。
- **静态服务防御**：只监听回环地址，只服务 `web/` 下的文件，拒绝 `..`、隐藏文件、
  反斜杠、NUL、非法编码，仅允许 `GET`/`HEAD`，并统一附带 CSP、
  `X-Content-Type-Options: nosniff`、`Referrer-Policy: no-referrer`、
  `Cache-Control: no-store`、`Cross-Origin-Resource-Policy: same-origin`。
- **无外部依赖**：无 npm 依赖；浏览器自动化通过内置 WebSocket 直接讲 CDP，
  Chrome 启动参数带 `--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1`，
  测试另断言页面全程未请求任何非 `127.0.0.1` 地址。

## 已知边界

- 在支持 Permissions Policy 的 Chromium/Firefox/Safari 中，祖先声明为
  `'none'` 时 `requestFullscreen()` 会拒绝；本样例的自动化以本机 Chrome 为准。
- 直接以顶层文档方式打开内页（`/previews/*.html`）时不受 iframe 策略限制，
  全屏通常允许——这属于浏览器正常的上下文差异，`edge.test.mjs` 对此有显式说明性断言。
