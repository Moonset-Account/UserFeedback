# 帧缓存两步处理与移交核验

纯前端实现，无任何第三方依赖、无外部网络请求。所有输入均为脚本生成的**合成字节数据**，
服务只绑定 `127.0.0.1`。

## 题面语义与实现对应

| 题面要求 | 实现位置 |
| --- | --- |
| 两步图像处理共用一批帧 | `src/pipeline.js`：同一批 `ArrayBuffer` 帧依次经过两个处理者 |
| 第一步改动首字节 | `src/frames.js` 的 `mutateFirstByte`（固定规则 `首字节 ^ 0xA5`，可预测复算），在处理者 A 内执行 |
| 第二步读取首尾校验值 | `src/frames.js` 的 `readChecksum`，在处理者 B 内执行 |
| 返回次序和帧编号必须对应 | 流水线按 `sequence` / `reverse` 次序处理，结果带 `position` 与 `frameId`，测试逐一核对 |
| 32 个 64KiB 帧在两个处理者之间往返 | 默认配置 32 帧 × 65536 字节，每帧 A→B、B→A 共 2 次移交，合计 64 次 |
| 每次移交后上一持有者旧缓存可读字节总数必须为零 | `transfer` 模式：移交走转移列表，源 `ArrayBuffer` 被分离（detached），`byteLength` 归零、构造视图抛 `TypeError`；`src/handoff.js` |
| 对照：错误实现累计约 4MiB 旧缓存仍可读 | `copy` 模式：每次移交做 `slice` 复制，源缓存保留。64 × 64KiB = **精确 4 MiB（4,194,304 字节）** |
| 更换帧长、返回次序反过来同样核对 | 页面参数可调；测试覆盖 128KiB / 1KiB / 7 字节 / 1 字节与 reverse 组合 |

### 两种移交模式

- **transfer（合规）**：
  - 现代浏览器 / Node ≥17：`structuredClone(buffer, { transfer: [buffer] })`
  - Node 16 等旧环境自动兜底：`MessageChannel` 的 `postMessage(buffer, [buffer])`
  - 两条路径语义一致：源缓存立即 detached，接收方拿到同一份内存。
- **copy（对照，故意不合规）**：`buffer.slice(0)` 产生副本，交出方继续完整持有旧缓存，
  用于真实复现“交出去的旧缓存仍可读”的情形，并量化其字节数。

## 目录结构

```
index.html            浏览器入口（参数面板 + 结论 + 核验清单 + 结果表 + 移交记录 + 测试区）
index.js              页面交互与渲染
styles.css            样式
src/frames.js         合成帧构造、确定性填充、首字节改动、首尾校验值
src/handoff.js        transfer / copy 移交原语与 detached 判定
src/pipeline.js       两步往返流水线与全部核验逻辑
tests/cases.js        10 项真实断言用例（浏览器与 Node 共用）
tests/node-run.js     Node 测试入口
tests/browser-test.js 浏览器测试渲染
serve.sh              本地静态服务脚本（127.0.0.1）
```

## 运行与核验

### 1. 浏览器（推荐）

```bash
./serve.sh            # 等价于 python3 -m http.server 8000 --bind 127.0.0.1
```

打开 <http://127.0.0.1:8000/>：

- 页面加载即自动运行题面基线（32 × 64KiB、transfer、顺序），并自动跑全部内置测试；
- 可修改帧数量、帧长、返回次序、移交模式后点“运行”；
- 点“同参数 transfer / copy 对照”可并排看到两种实现的旧缓存累计可读字节与耗时；
- “移交记录”表逐次列出每次移交后上一持有者旧缓存是**已分离**还是**仍保留**及可读字节数。

### 2. Node 命令行（同一套用例）

```bash
node tests/node-run.js
# 或
npm test
```

退出码非 0 即有用例失败。

## 测试覆盖（均为真实断言，无 mock 结果）

1. 基线：32×64KiB transfer，64 次移交旧缓存累计可读 = 0，每次源缓存均 detached
2. 对照：32×64KiB copy，旧缓存累计可读精确等于 4 MiB
3. reverse 反序：返回帧编号 31..0 与返回位置逐一对应，旧缓存仍为 0
4. 更换帧长：128KiB / 1KiB / 7（奇数）/ 1 字节全部核对（1 字节帧首尾同字节，改动后两校验值相等）
5. 反序 + 4096 字节组合条件，含同参数 copy 对照
6. 边界：0 长度帧（校验值为 null、仍逐次移交）
7. 边界：单帧往返（恰好 2 次移交、方向 A→B / B→A）
8. 边界：0 帧空流水线
9. 移交原语语义：transfer 后构造视图抛 TypeError；copy 产生独立副本且源仍可读
10. 性能冒烟：2 MiB 往返移动在 5s 内完成并输出耗时与吞吐（MiB/s）

## 边界与合规说明

- 全部数据为本地确定性合成内容：`view[i] = (frameId + i) & 0xff`，期望值可手工复算；
- 仅监听 localhost，不安装依赖、不访问外部目标、不读取凭据、不上传任何数据；
- 本项目只做功能与性能验证，不包含任何漏洞利用、过滤绕过或规避检测内容。
