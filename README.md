# 字幕工具：竞态安全的句子选择 + 可中断无跳变渐变 + 动效包按需加载

纯原生 ESM 实现，**零依赖、零构建、零联网**。所有输入均为本地合成数据，
服务只绑定 `127.0.0.1`，不访问任何外部目标、不读取凭据、不上传任何内容。

## 目录结构

```
index.html                      浏览器入口（手动核验台）
serve.mjs                       零依赖本地静态服务（仅监听 127.0.0.1）
package.json
src/
  selection-coordinator.mjs     竞态安全的选择协调器（单调 token + 回执确认）
  anim-pack.mjs                 动效内核，2996 字节（< 3KiB），仅按需动态加载
  subtitle-player.mjs           播放器：懒加载动效包 / 减少动态效果即时路径
  data.mjs                      合成字幕数据
tests/
  coordinator.test.mjs          乱序回执竞态（含 3! 全排列边界）
  anim-engine.test.mjs          渐变中断/反向连续性（跳变量 ≤ 0.002）
  player.test.mjs               播放器集成（懒加载、竞态、减少动态效果、模式切换）
  static-lazy.test.mjs          动效包体积与“入口不静态引用”静态核验
  http-smoke.test.mjs           真实 localhost 服务下的首屏传输核验
  helpers/dom-shim.mjs          零依赖 DOM/rAF 测试垫片（手动确定性时钟）
  browser/
    runner.html                 浏览器自动化核验页（真实 DOM + 真实网络计数）
    frame.html                  隔离测试帧
    frame-controller.mjs        帧内命令控制器
```

## 一、运行

### 1. 启动本地静态服务（任选其一）

```bash
# 方式 A：零依赖 Node 服务
node serve.mjs 8080

# 方式 B：系统自带 Python（等价）
python3 -I -m http.server 8080 --bind 127.0.0.1
```

然后浏览器打开：

- 手动核验台：<http://127.0.0.1:8080/index.html>
- 浏览器自动化核验：<http://127.0.0.1:8080/tests/browser/runner.html>

> 必须通过 HTTP 打开（`file://` 下 ES 模块动态 import 会被浏览器安全策略拦截）。

### 2. Node 自动化测试（无需浏览器）

```bash
node --test "tests/*.test.mjs"
# 或
npm test
```

当前结果：**20/20 通过**。

## 二、三条需求与实现/核验的对应关系

### 需求 1：回执乱序时，读者看到和读到的始终是最后选中的句子

- 实现：`SelectionCoordinator` 每次 `select()` 发放单调递增 token，
  完成回执调用 `confirm()` 时只有“仍是最新 token”的请求才会提交到辅助阅读区；
  旧句回执（无论多晚到）被静默丢弃，且同一回执重复确认只生效一次。
- 核验：
  - `tests/coordinator.test.mjs`：逆序回执、全排列（6 种回执顺序）、重复确认、过期边界。
  - `tests/player.test.mjs`：连选 A→B→C 且回执 C→B→A 逆序到达，阅读区最终只显示 C。
  - 浏览器 `runner.html` 用例 1、2：隔离帧内手动持有/释放回执，20 轮快速连选验证阅读区不倒退。

### 需求 2：普通模式渐变中可反向，中断瞬间透明度跳变量 ≤ 0.002

- 实现：`anim-pack.mjs` 的 `fadeTo()` 被新渐变中断时，新渐变从
  `getOpacity()` 读到的**中断瞬间实际透明度**起步，并同步先写回相同值，
  因此中断瞬间同步观测跳变严格为 0；被中断的旧渐变 Promise 以当时实际透明度结算。
- 核验：
  - `tests/anim-engine.test.mjs`：中点反向、7 段往返每段中断采样（断言 `j <= 0.002`，本实现为 0）、
    零时长即时路径、取消后重启。
  - `tests/player.test.mjs`：`hide()` 淡出到 50% 后 `show()` 反向，断言反向瞬间零跳变且最终收敛到 1。
  - 浏览器用例 5、6：真实 rAF 下中断跳变 ≤ 0.002、零进度立即反向、完成后反向。

### 需求 3：3KiB 动效包不占首屏；首次播放最多加载一次；减少动态效果时零请求且即时显示

- 实现：
  - `index.html` 不出现任何 `anim-pack` 引用，也没有 `<script src>`；
    动效包只在 `subtitle-player.mjs` 内通过 `import()` 动态加载，Promise 缓存保证最多一次。
  - `matchMedia('(prefers-reduced-motion: reduce)')` 命中时走即时路径：
    直接写目标透明度并立即确认回执，**完全不触碰动效包**。
- 核验：
  - `tests/static-lazy.test.mjs`：`anim-pack.mjs` = 2996 字节 ≤ 3072；入口无静态引用；
    仅播放器含动态 import。
  - `tests/http-smoke.test.mjs`：真实起 `127.0.0.1` 服务，首屏 HTML 与首波模块均不含动效包请求，
    动效包可独立按需获取且 MIME 正确。
  - `tests/player.test.mjs`：减少动态效果下 `engineLoading/engineLoaded` 恒为 false；
    模式中途切换后首次普通播放才加载且仅一次。
  - 浏览器用例 3、4：`performance.getEntriesByType('resource')` 真实计数——
    普通模式恰好 1 次请求；减少动态效果（帧内覆盖 matchMedia 模拟系统设置）全程 0 次。

## 三、手动核验步骤（index.html）

1. 打开页面，观察“动效包已加载: false”。
2. 点击任意句子按钮：状态区变为“动效包已加载: true”，之后再点其他句子、淡入/淡出，
   该状态不变（DevTools Network 中 `anim-pack.mjs` 只出现一次）。
3. 点击“连选 A→B→C，并让 A 的回执最后到”：辅助阅读区最终稳定显示 C，不会闪回 A/B。
4. 点“淡出”后立即点“淡入”：字幕在渐变中途平稳反向，无闪烁/跳变。
5. 勾选“模拟减少动态效果”：字幕立即到位、回执立即确认；DevTools Network 中
   始终没有 `anim-pack.mjs` 请求（可在勾选状态下刷新页面后再操作以获得干净计数）。

## 四、边界与约束说明

- 全部测试数据为 `src/data.mjs` 内合成文本；网络仅发生在 `127.0.0.1` 本地服务。
- 本项目只做前端功能与性能验证，不包含、也不测试任何漏洞利用、过滤绕过、入侵或规避行为。
- 不依赖任何第三方包，`package.json` 无 dependencies，无需 `npm install`。
