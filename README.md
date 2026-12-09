# 双环境资源响应累计实验台

纯前端实现（HTML + ES Module + Web Worker），只使用**合成输入**与 **localhost**，
不联网安装依赖、不访问外部目标、不读取凭据、不上传任何数据。

## 1. 题面规则与实现对应

| 题面要求 | 实现位置与做法 |
| --- | --- |
| 主文档与后台工作线程独立请求同样的底图、图例和标尺 | `js/app.js` 每波先起一个新 `Worker`（`worker.js`）请求本波地址，主文档随后对**同样的 URL** 再请求一次；项目在三类资源间按序轮转（`kindOfItem`） |
| 两个环境的真实响应都计入分类总次数和解码字节 | 线程有独立的 `PerformanceResourceTiming` 集合，自行采集后 `postMessage` 回传；主文档采集自己的条目；两边条目都进入 `ResourceStore.addEntries`，**同 URL 不去重** |
| 每波结束就能看到截至当时的累计值 | 每波结束调用 `store.snapshotWave()` 深拷贝冻结累计值，渲染到「每波结束时的累计快照」面板 |
| 随后结束的线程不能带走其贡献 | 条目在 `worker.terminate()` 之前已入账；累计值只增不减，终止线程不回滚任何数据（测试 T10 核验） |
| 24 项、每环境每波最多 4 个请求 → 原始计时条目合计最多 8 个 | `ResourceStore` 的滚动上限 = `K × 2`；24/K4 共 6 个整波，任何时刻原始条目恒为 8（测试 T2） |
| 37 项、每波各 5 个 → 保留 10 个，最后半波的响应也计入 | 37/K5 共 7 个整波 + 1 个 2 项半波；FIFO 滚动后保留第 7 波 6 条 + 第 8 波 4 条，半波 4 条全部在列（测试 T3） |
| 清空主文档记录会漏掉重复地址（缺陷场景） | 每波**先快照、后** `performance.clearResourceTimings()`；线程条目本来就不在主文档 buffer 里，靠消息回传，因此清空动作不丢任何贡献（测试 T2、T4） |

## 2. 目录结构

```
index.html               浏览器入口（实验台 UI）
worker.js                后台工作线程（独立请求 + 独立 timing 采集）
js/config.js             底图/图例/标尺三类资源定义
js/wave-runner.js        波次规划、轮转、任务构造、fetch 与条目归一化
js/resource-store.js     累计统计 + 原始条目 FIFO 滚动 + 快照冻结
js/app.js                双环境编排（Worker 生命周期、先快照后清空）
js/ui.js                 页面渲染与交互
assets/basemap.svg       合成底图
assets/legend.svg        合成图例
assets/ruler.svg         合成标尺
tests/harness.html       浏览器核验入口（11 个用例）
tests/harness.js         正常 + 边界条件断言
tools/server.py          127.0.0.1 静态服务（统一 no-store，保证真实响应）
tools/run-headless-tests.js  零依赖 Node + 本机 Chrome 无头核验
```

## 3. 本地运行

需要 Python 3（静态服务）和 Google Chrome / Chromium（无头核验可选）。

### 3.1 手动浏览

```bash
python3 tools/server.py 8123
```

然后打开：

- 实验台：<http://127.0.0.1:8123/index.html>
- 核验页：<http://127.0.0.1:8123/tests/harness.html>

页面默认参数就是题面场景（N=24、K=4），可改成 N=37、K=5 复现半波场景；
勾选「图例请求不存在的地址」可复现 404 边界。

### 3.2 一键无头核验（推荐）

```bash
node tools/run-headless-tests.js
# 或
npm test
```

脚本会自动：启动 `tools/server.py`（若端口未占用）→ 用本机 Chrome 的
headless 模式打开核验页 → 通过 DevTools Protocol 读取
`window.__harnessResults` → 打印每个用例的 PASS/FAIL，全部通过退出码为 0。
全程零 npm 安装、零外部网络。

### 3.3 离线纯逻辑核验（不开浏览器、不联网）

```bash
node tools/offline-logic-check.js
# 或
npm run test:logic
```

在 Node 进程内以桩模块加载 `wave-runner.js` 与 `resource-store.js`，
核验波次规划、类别轮转、FIFO 滚动、24/4 与 37/5 两组数量真值、快照冻结。
涉及 fetch / Worker / Performance Timing 的断言只在浏览器核验页中运行。

### 3.4 语法自检

```bash
npm run syntax
```

## 4. 核验用例清单（真实断言，非模拟）

| 用例 | 覆盖点 |
| --- | --- |
| T1 / T1b | 波次规划纯函数：24/K4、37/K5、N=0、K>N、非法参数、类别轮转 |
| T2 | 24 项/K4：48 次真实响应、每波两环境各 4 条、原始条目恒 8、先快照后清空 |
| T3 | 37 项/K5：74 次响应、保留 10 条、末半波 4 条全部保留 |
| T4 | 同 URL 在两个环境各保留一条，绝不按地址去重 |
| T5 | `decodedBodySize` 与三个 SVG 文件的实际字节逐一相等 |
| T6 | 每波快照为深拷贝冻结，后续波次不改写历史 |
| T7 | 404 边界：真实响应仍计入次数、HTTP 状态 404、解码字节 0、其他类别不受影响 |
| T8 | N=0：无波次、无条目、累计全 0 |
| T9 | K>N：单个半波，4 条全部保留，上限仍为 10 |
| T10 | 线程每波终止后贡献不丢失，新线程独立计时 |
| T11 | FIFO 滚动稳定性：任意时刻不超过 2K，末半波条目正确保留 |

## 5. 边界与性能说明

- 所有响应带 `Cache-Control: no-store`，且每个 URL 带波次 token，
  保证统计到的都是真实网络响应而不是缓存复用。
- 主文档计时 buffer 每波清空，天然不会撞上浏览器默认的 resource timing 条数上限；
- 线程每波新建、用后即终止，线程内 buffer 每波从零开始；
- 原始计时条目在应用层按 `2K` 做 FIFO 滚动，内存占用有上界；
- fetch 串行 await，避免瞬时连接洪峰；失败只记录结果、不中断整波。
