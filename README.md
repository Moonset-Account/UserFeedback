# 校线方格 · 交叉点标签同步（纯前端）

两组校线（n 根横线、n 根竖线）形成 n×n 方格。**一次通知只移动一根横线和一根竖线**，
每个交叉点是一个浏览器标签，文本同时由该位置两条线的当前坐标成对生成
（格式 `横X｜竖Y`）。停在原位置的通知照常收到，但交叉点文本改写为零。

## 题面规则的落地方式

| 规则 | 实现 |
| --- | --- |
| 一次通知只涉及一横一竖 | `createPlan(model, hIndex, hTarget, vIndex, vTarget)` 单一入口，表单与拖拽都走它 |
| 交叉点同时显示两条线的新坐标 | 标签由 `labelFor(model, r, c)` 成对生成，不存在“只更新一半”的写入路径 |
| 不应短暂出现新旧坐标拼合 | 固定顺序：先 `applyPlan` 改完两条线坐标，再在同一个同步调用内对受影响格各做**一次**完整 `textContent` 赋值；测试拦截 setter，断言每次写入只能是整旧或整新标签 |
| 确有位移时改写至多 2n−1 | 受影响集合 = 移动横线的整行 ∪ 移动竖线的整列，交叉格去重：双线 `n+n-1=2n-1`、单线 `n` |
| 停在原位时为零 | `noop` 计划 `affected=[]`，视图直接返回 0，不触碰任何交叉点 |
| 边长 17–37 | 页面提供 17、37 预设及边界测试；另提供 3×3 用于随附样例 |

## 目录结构

```
index.html                  演示入口（表单通知 + 指针拖拽 + 计数/日志）
src/
  model.js                  纯数据模型与移动计划（无 DOM 依赖）
  view.js                   DOM 视图，同步原子刷新
  controller.js             应用控制器，sendNotification 为唯一通知入口
  main.js                   页面装配与拖拽交互
  styles.css
tests/
  node/                     Node 单元/集成测试（node:test + 最小假 DOM）
    fake-dom.js             捕获每次 textContent 赋值
    model.test.js
    view.test.js
    controller.test.js
  browser/
    test.html               浏览器真实 DOM 测试页
    browser-tests.js        拦截真实元素 textContent setter，8 个用例含计时
scripts/serve.sh            本地静态服务启动脚本
```

## 运行与核验

### 1. Node 自动化测试（无需联网、无需安装依赖）

```sh
node --test "tests/node/*.test.js"
# 或
npm test
```

当前共 19 个用例，覆盖：随附样例首轮 5 次/二轮 0 次、2n−1 上界（n=17/37）、
单线 n 次、noop 零写入、逐格“无拼合”断言、多轮累计、非法输入、控制器计数与网格切换。

### 2. 本地 HTTP 静态服务 + 浏览器入口

```sh
./scripts/serve.sh          # 默认 8080，端口可传参：./scripts/serve.sh 9000
# 等价于：python3 -m http.server 8080 --bind 127.0.0.1
```

然后浏览器打开（均为 localhost，不访问任何外部地址）：

- 演示页：`http://127.0.0.1:8080/index.html`
- 真实 DOM 测试页：`http://127.0.0.1:8080/tests/browser/test.html`

测试页也可直接用 `file://` 打开（脚本均为相对路径，无模块跨域问题）。

### 3. 演示页操作

- **表单**：填横线/竖线序号与目标坐标，点“发送通知”；点“重发同样通知”可观察停在原位时零改写。
- **拖拽**：在任意交叉点按住，纵向移动横线、横向移动竖线，松手即发一次通知；未离开原位松手记为 noop。
- **预设**：一键切换 3×3（题面样例）、17×17（下边界）、37×37（上边界）。
- 右侧实时显示通知数、位移/原位数、本轮改写数与 `2n−1` 上限对照、累计写入和通知日志。

### 4. 随附样例的核验路径

输入：3×3，横线/竖线起始坐标 0、1、2；将 1 号横线移到 10、2 号竖线移到 20，
再收到同样通知。

1. 打开演示页即默认 3×3，表单预填 `横1→10 / 竖2→20`，点两次“发送通知”；
2. 第一轮计数显示 **改写 5**（行 {1,0..2} 与列 {0..2,2} 去重后 5 格），
   交叉格 (1,2) 显示 `横10｜竖20`；
3. 第二轮显示 **改写 0**，通知日志标记“原位”；
4. Node 侧对应 `model.test.js` 与 `view.test.js` 中的“随附样例”用例，
   浏览器测试页对应用例 1。

### 5. 无头浏览器（可选，需本机允许 Chrome 执行）

```sh
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  --headless --disable-gpu --virtual-time-budget=5000 --dump-dom \
  "http://127.0.0.1:8080/tests/browser/test.html?headless"
```

`?headless` 时页面把 `ALL-PASS n/n` 写入 `<title>` 并把逐用例结果打印到控制台。

## 边界与约束说明

- 所有输入均为页面合成数据，仅使用 localhost / file 协议，无外部请求、无凭据读取。
- 序号越界、非整数坐标等非法通知会抛错且不改变任何计数（测试已覆盖）。
- 本项目只做前端功能与性能验证，不包含任何漏洞利用、过滤绕过或规避相关代码。
