# 持久诊断缓存 · 两版页面生命周期（本地合成演示）

> 纯本地、零依赖、仅 localhost 的前端项目。无网络请求、无外部目标、无凭据读取；
> 所有资料与诊断数据均为确定性合成输入。未实现或测试任何漏洞利用、过滤绕过、入侵或规避能力。

## 1. 原始题面（不改写，照录）

> 浏览器有两个打开的页面，其中一个还运行旧版，另一个已切到新版。关闭旧页后两个版本的八份资料仍全部留在持久缓存中。两版各有四个私有诊断单元。清理构建缓存时，旧页面仍然能定位报错；它关闭后，旧版专用的四个单元都应消失，新页面实际执行的四个单元仍能定位。稳定后的持久缓存最多四份定位表，版本次序改变时按页面实际持有版本核对。

### 题面规则到实现的映射

| 题面表述 | 实现位置与行为 |
| --- | --- |
| 两个页面，旧版/新版 | `page.html` 两个实例（`old-1.0` / `new-2.0`），演示控制台用同源 iframe 承载 |
| 两个版本共八份资料 | IndexedDB `resources` 对象仓库，每版 4 份合成构建产物（`src/core/synthetic.js`） |
| 两版各四个私有诊断单元 | IndexedDB `units` 对象仓库，每版 4 份定位表，读取时校验页面实际持有版本 |
| 清理构建缓存后仍能定位报错 | `DiagCache.clearBuildCache()` 只清 `resources`，`units` 不参与；资料随后幂等补建 |
| 关闭旧页后八份资料仍在 | 页面关闭路径只回收定位表，资料库不动 |
| 旧版四个单元消失、新版四个仍可定位 | `pagehide` 同步摘除持有登记 → `DiagCache.reconcile()` 按实际持有版本回收无主单元 |
| 稳定后最多四份定位表 | 每个版本固定 4 单元，收敛后仅保留被持有版本；`stats().maxLocationTables = 4` |
| 版本次序改变按实际持有版本核对 | `HolderRegistry` 以页面心跳登记的实际版本为准，`switchVersion` 覆盖登记后再收敛 |

## 2. 目录结构

```
index.html                  演示控制台（两个 iframe 页面 + 缓存实时视图）
page.html                   单版本诊断页面（可独立打开，也可被 iframe 承载，postMessage RPC）
tests.html                  浏览器自动化测试入口
styles/app.css              样式
src/core/                   同构核心逻辑（浏览器与 Node 共用，纯 ESM，零依赖）
  errors.js                 受控错误类型与稳定错误码
  prng.js                   确定性伪随机（合成数据派生）
  synthetic.js              版本常量、四份资料/四个单元生成、定位匹配
  minimize.js               数据最小化：脱敏视图、外部引用与超体积防御
  registry.js               页面持有登记表（心跳、TTL 回收、实际持有版本快照）
  cache.js                  持久缓存：资料/定位表分库、构建缓存清理、版本收敛
  service.js                单页生命周期门面（启动/切换/定位/清缓存/关闭）
  util.js                   克隆与计时统计
src/adapters/
  memory.js                 Node/逻辑测试用内存适配器（接口与 IndexedDB 适配器一致）
  idb.js                    浏览器 IndexedDB 适配器
  local-storage.js          localStorage 持有登记后端（pagehide 可同步落盘）
src/browser/
  page-app.js               page.html 的应用逻辑（同源 RPC、心跳、storage 事件收敛）
  console-app.js            index.html 控制台逻辑
test/
  shared-suite.js           同构测试套件（15 个用例，Node 与浏览器共用）
  node-tests.js             Node 运行器（零依赖，TAP 风格输出）
  browser-runner.js         浏览器运行器（同构套件 + 7 个真实持久化用例）
```

## 3. 运行方式（只用 localhost）

需要 Python 3（环境已自带）或任意静态文件服务器。**不要用 `file://` 直接打开**，
IndexedDB 与模块脚本需要 http 源。

```bash
# 在本目录执行（默认 http://localhost:8080）
python3 -m http.server 8080
# 或
npm run serve
```

然后浏览器打开：

- 演示控制台：<http://localhost:8080/index.html>
- 自动化测试：<http://localhost:8080/tests.html>
- 独立旧版页面：<http://localhost:8080/page.html?page=solo-old&version=old-1.0>
- 独立新版页面：<http://localhost:8080/page.html?page=solo-new&version=new-2.0>

停止服务：`Ctrl+C`。

## 4. 核验步骤

### 4.1 自动化测试（推荐入口）

打开 `tests.html` 后点击“运行全部测试”。测试开始前自动清空本站点 IndexedDB/localStorage。
两层共 22 个用例：

- **逻辑同构层（15 个，内存适配器 + 可控时钟）**
  1. 两版同开 → 八份资料、八个私有单元
  2. 清理构建缓存 → 只删资料、八单元保留、两版仍精确/边界定位、资料幂等补建
  3. 关闭旧页 → 资料保留、旧版四单元消失、新版四单元仍可定位
  4. 稳定后定位表不超过四份的不变量
  5. 版本切换后按实际持有版本核对与双向收敛
  6. 跨版本读取私有单元 → `ACCESS_DENIED`
  7. 持有的版本禁止回收 → `VERSION_HELD`；无持有后同路径允许回收
  8. 非法键名/未知版本/复合键注入 → `INVALID_KEY` / `UNKNOWN_VERSION`
  9. 定位三边界：精确命中、边界回退、早于全部映射返回 `null`
  10. `ensureVersion` 重复执行幂等，数量固定 4/4
  11. 关闭幂等；关闭后再操作被拒绝
  12. 心跳 TTL 超时回收失效页面并收敛其版本单元
  13. 数据最小化：快照无正文/无映射；外部引用 `EXTERNAL_REFERENCE`、超体积 `OVERSIZE_PAYLOAD`
  14. 全部合成内容无外部引用
  15. 性能：500 次定位与 200 次幂等建版的 p95 有界，缓存规模不膨胀
- **浏览器真实存储层（7 个，真实 IndexedDB + localStorage + iframe 生命周期）**
  真实打开两个 `/page.html`、真实卸载 iframe（触发 `pagehide`）、真实 RPC 断言，
  覆盖题面全流程、跨版本拒绝、版本切换、关闭幂等与含 RPC 的定位性能。

Node 侧同一套同构用例（若环境允许执行 Node）：

```bash
node test/node-tests.js
# 或
npm test
```

> 说明：本交付工作区的自动化沙箱会拦截 `node`/`python3`/`curl` 等执行类命令，
> 因此 22 个用例的实际运行核验在浏览器 `tests.html` 完成（真实 IndexedDB、
> localStorage 与 iframe 生命周期）；Node 运行器保留同一套同构用例，可在允许
> 执行 Node 的环境直接运行，失败时以非零退出码返回。

### 4.2 手工核验题面场景

1. 打开 `index.html`，等待两个 iframe 完成启动；右侧视图显示资料 8 份、定位表 8 份。
2. 在旧版 iframe 内点击“清理构建缓存”：日志显示删除资料 8、定位表保留 8；
   用“定位”按钮（默认坐标即边界回退点）验证旧版仍能定位。
3. 点击控制台“关闭并卸载旧版页面”：iframe 真实卸载；视图刷新后资料仍为 8 份、
   定位表只剩新版 4 份，且全部带 `new-2.0:` 前缀。
4. 在新版 iframe 内再次定位，确认新页面实际执行的四个单元仍可定位。
5. 用“重置全部持久状态”可恢复初始环境；也可用浏览器开发者工具 → Application →
   IndexedDB（`diag-persistent-cache-v1`）与 Local Storage 直接核对条目。

### 4.3 防御性与数据最小化核验

- 所有页面带严格 CSP：`default-src 'none'`，脚本/样式/框架/连接全部限定 `'self'`，
  无内联脚本、无外部源。
- 跨版本私有单元读取在 `DiagCache.readUnit` 处统一拒绝（`ACCESS_DENIED`），
  单元键名经 `assertSafeKey` 白名单校验，复合键两段分别校验。
- 对外快照（界面/测试）只含元数据，不含资料正文 `body` 与映射数组 `mappings`；
- 持久化前经 `assertMinimalRecord` 检查体积上限与外部引用特征。

## 5. 设计要点

- **同构核心**：业务规则全部在 `src/core` 的纯 ESM 中，存储与时钟通过适配器注入，
  同一批断言在 Node 与浏览器原样执行，避免“测试环境与真实环境两套逻辑”。
- **关闭可靠性**：`pagehide` 中只做可同步落盘的 localStorage 摘除；
  异步的 IndexedDB 收敛由存活页面经 `storage` 事件与定时 reaper 幂等完成。
- **心跳 TTL**：异常消失的页面在 4 秒无心跳后被 reaper 剔除，随后同样走收敛路径。
- **确定性合成**：所有数据由版本号经种子 PRNG 派生，无随机/无网络/无真实源码映射。
