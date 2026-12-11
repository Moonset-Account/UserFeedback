# 试映页 · 同语种导演版/院线版双字幕轨（纯前端、仅本地）

纯静态实现，无构建步骤、无第三方依赖、无外部网络请求。所有字幕均为合成数据，
仅通过 `127.0.0.1` 本地静态服务打开。

## 1. 题目要求与实现对应

| 题目要点 | 实现方式 | 位置 |
| --- | --- | --- |
| 同语种两条轨，时间区间重叠、行数不同；短句版面 24px、长句 48px | 合成数据：院线版单行（`line-height:24px`）、导演版同区间两行（48px）；`.cue` 行高锁定 24px | `src/data.js`、`styles.css` |
| 切换时旧轨文件可能后到 | 每次“选用”分配单调递增请求代次 `requestId`；响应到达时代次过期则整份丢弃，绝不渲染 | `src/app.js:94-113`、`src/loader.js` |
| 窄屏字幕晚一帧成形，画面上下跳 | 字幕槽绝对定位、**始终固定预留 48px**，舞台用 `aspect-ratio` 锁高；字幕在状态变更同一轮**同步渲染**，不等下一帧 | `styles.css`（`.stage`/`.subtitle-slot`）、`src/app.js:39-56` |
| 偶尔留下上一版台词 | 切版同步 `textContent=''` 并进入等待态；无台词时刻 `replaceChildren()` 清空，杜绝残留 | `src/app.js:39-56,97-103` |
| 冷页来回换版，只显示最近所选版本的活跃字幕 | 代次守卫 + 单槽单 `.cue` 渲染；竞态/连切场景由 T04–T07、T11 覆盖 | `tests/suite-wide.js` |
| 隐藏轨的编辑提示仍可用 | 两个版本的“编辑提示”按钮均不依赖活跃状态，可打开、查看全部 cue、保存备注（内存） | `index.html`、`src/app.js:146-175` |
| 每次 等待→就绪，控制条相对视口位移 ≤ 1 CSS 像素 | 舞台高度恒定 + 控制条在正常流；T10/N02/N03 用 `getBoundingClientRect()` 多阶段采样断言 | `tests/suite-wide.js`、`tests/suite-narrow.js` |

## 2. 目录结构

```
index.html            试映页入口（播放器、字幕轨面板、编辑提示弹层）
styles.css            固定槽位/无回流布局
src/data.js           合成双轨字幕（短句 24px / 长句 48px）
src/loader.js         本地模拟加载器（timed 定时器 / manual 测试投递两种模式）
src/app.js            状态机、请求代次守卫、同步渲染、控制条、编辑提示
tests/runner.html     浏览器内测试运行器入口
tests/runner.js       套件装配与结果汇总（暴露 window.__testResults）
tests/framework.js    断言、离屏 iframe 启动器、真实布局测量
tests/suite-wide.js   宽屏 13 条：正常/竞态后到/边界时刻/编辑提示/位移
tests/suite-narrow.js 窄屏 4 条：360px 晚帧、24/48 版面、反复换版稳定性
tools/serve.mjs       Node 零依赖静态服务（仅 127.0.0.1）
tools/serve.py        Python 零依赖静态服务（备选）
tools/run-tests.mjs   零依赖 CDP 无头核验器（自动拉起本机 Chrome）
```

## 3. 运行方式（浏览器手动）

任选一种静态服务（不要用 `file://`，ES Module 需要 http 来源）：

```bash
# Node（无第三方包）
node tools/serve.mjs            # 默认 http://127.0.0.1:8123

# 或 Python（无第三方包）
python3 tools/serve.py 8123
```

然后浏览器打开：

- 试映页：`http://127.0.0.1:8123/index.html`
  - 普通模式：字幕轨用 320ms 定时器模拟文件到达（`?loadMode=timed`，默认）
  - 手动模式：`http://127.0.0.1:8123/index.html?loadMode=manual`
    （文件保持在途，便于在控制台用 `__screening.loader.flush('director')` 精确复现“后到”）
- 测试运行器：`http://127.0.0.1:8123/tests/runner.html`
  - 仅宽屏：`tests/runner.html?suite=wide`；仅窄屏：`?suite=narrow`

## 4. 自动核验（无头 Chrome，零依赖）

```bash
node tools/run-tests.mjs          # 宽屏 900px + 窄屏 360px 两套视口全跑
node tools/run-tests.mjs wide     # 只跑宽屏 13 条
node tools/run-tests.mjs narrow   # 只跑窄屏 4 条
```

脚本会：启动本地静态服务 → 用 `--headless=new` 拉起本机 Chrome（独立临时
profile，结束即删）→ 通过 CDP 打开测试运行器 → 收集每条用例的真实 DOM 断言结果，
按结果以退出码 0（全过）/1（有用例失败）/2（核验器异常）结束。Chrome 路径可通过
环境变量 `CHROME_BIN` 覆盖。

## 5. 测试清单（真实正常与边界条件，无 mock DOM）

宽屏（900px，`tests/suite-wide.js`）：

- T01 冷页默认选用院线版，等待态无残留文本、槽位固定 48px
- T02 就绪后 1s 处院线短句上屏，元素版面 24px（对应公开输入样例）
- T03 切导演版：等待期清空旧句，就绪后 1s 处两行长句 48px
- T04 旧轨后到：先选导演再选院线，导演文件晚到也不覆盖最近选择
- T05 反向后到：院线文件晚于导演版到达，画面只显示导演版
- T06 冷页连续 5 次来回换版、两文件任意顺序到达，最终只呈现最近版本
- T07 切换同一轮同步检查：旧台词立即消失、进入等待态
- T08 边界时刻：半开区间 `[start,end)`，覆盖 0 / 2.999 / 3.0 / 5.0 / 7.0 / 8.0
- T09 隐藏轨编辑提示：按钮未禁用、弹层列出全部 cue、备注可保存；两轨相互独立
- T10 8 个阶段（等待/就绪/24px/48px/再等待/再就绪/换句）采样控制条，位移 ≤1px（含水平与高度）
- T11 无台词时刻槽内为空且无残留 cue，回到区间可再次上屏
- T12 timed 真实定时器模式端到端可用，加载前后控制条位移 ≤1px
- T13 播放/暂停合成时钟：越过 1s 自动出字幕，暂停后时间冻结

窄屏（360px，`tests/suite-narrow.js`）：

- N01 窄屏下短句 24px、长句 48px 仍成立，长句按两个行盒渲染
- N02 窄屏等待→就绪全周期：控制条、舞台上沿、字幕槽高度位移均 ≤1px
- N03 窄屏 6 次长短句反复切换：无跳动、无旧版残留、槽内始终仅一条 cue
- N04 等待态即保留完整 48px 槽位，就绪瞬间无高度/位置突变

测量全部基于被测页面真实渲染的 `getBoundingClientRect()` / `getComputedStyle()`，
被测页面运行在独立离屏 iframe 中，每条用例独立销毁重建，避免状态串扰。

## 6. 边界与约束

- 仅合成输入与 localhost：不联网安装、不访问外部目标、不读取凭据、不上传任何数据。
- 只做前端功能与性能（布局位移）验证，不包含任何漏洞利用、过滤绕过、入侵或规避内容。
