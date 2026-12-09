# ClipGuard · 混合权限文档的授权剪贴数据最小化（本地合成验证）

## 背景与题面映射

模拟飞书类混合权限文档的局部复制场景：用户从一段文字中间选到下一段中间，
文档中交错分布公开节点、私有节点与内部编号（`nid-xxxx`），并含可见空格、
段间换行与 emoji。外发剪贴内容**只允许包含“实际选区 ∩ 可公开字符”**：

- 首尾的半段、可见空格、换行必须按选区交集原样保留；
- 私有节点即使位于选区正中也整体剔除，公开文本不得含内部编号；
- 外发字符总量不得超过实际获准选区长度（UTF-16 码元）；
- 逆向选区（anchor 在右、focus 在左）与正向结果必须一致。

**32 组用例** = 16 个确定性场景 × 正向/逆向选区。作为对照，朴素“整段复制”
把选区外扩到完整段边界，其相对实际获准选区的超额量在 32 组上**恰为 278 个
字符单位**（每方向 139：13 组 ×9 + 10 + 12），由夹具构造时的 `head/tail`
半段量在运行中断言保证，而非硬编码。

所有数据均为本地合成；不联网安装、不访问外部目标、不读取凭据、不上传。

## 目录结构

```
index.html                  交互演示入口（真实拖选 + 真实 copy 事件）
app.js                      演示页逻辑
src/
  core.js                   纯逻辑核心：run 交集提取 + 逐码元参考实现（双实现交叉验证）
  fixture.js                合成文档夹具与 16 场景 / 32 用例构造（含构造自检）
  naive.js                  对照：朴素整段复制（复现 278 超额与私有内容泄露）
  dom-extract.js            真实 DOM 适配：Range/Selection/TreeWalker/ClipboardEvent
  styles.css
tests/
  node-test.js              Node 逻辑测试（32 组 + 边界 + 性能）
  browser-test.html         浏览器自动化复核入口
  browser-test.js           真实 DOM/剪贴板事件 32 组复核
serve.sh                    127.0.0.1 本地静态服务
```

## 运行与核验

> 说明：本实现所在的受限沙箱禁止代理直接执行 `node`/`python3`（命令需人工授权且未放行），
> 因此以下命令需由你在本机终端执行；全部仅依赖 Node 内置模块与系统自带 Python，无需安装任何依赖。

### 1. Node 逻辑测试（无需浏览器、无需联网）

```bash
# 可选：零依赖语法自检（只解析不执行）
for f in src/*.js tests/*.js app.js; do node --check "$f" || echo "SYNTAX FAIL: $f"; done

node tests/node-test.js
```

覆盖：主路径与独立逐码元参考实现一致、正/逆向一致、长度上限、内部编号零泄露、
私有文本零泄露、子序列性质、emoji 代理对安全、折叠选区、纯私有选区、仅换行选区、
越界防御、逐用例超额量、32 组总超额 = 278、2000 段大文档性能（<100ms）。

### 2. 本地静态服务 + 浏览器测试

```bash
./serve.sh            # 默认端口 8123，仅绑定 127.0.0.1
# 或：python3 -m http.server 8123 --bind 127.0.0.1
```

全部脚本均为无模块依赖的经典脚本，也可直接用 `file://` 双击打开
`index.html` 与 `tests/browser-test.html`，但推荐走上面的 localhost 静态服务
（更贴近真实部署，且避免个别浏览器对本地文件的选择 API 限制）。

- 交互演示：<http://127.0.0.1:8123/index.html>
  可鼠标拖选（含反向拖选）或程序化选中，按 ⌘C/Ctrl+C 或按钮派发真实 `copy`
  事件；可切换“ClipGuard 最小化 / 朴素整段复制”对照外发长度与泄露情况。
- 浏览器自动化复核：<http://127.0.0.1:8123/tests/browser-test.html>
  页面加载即自动跑完 32 组真实 DOM 用例（真实 `Range`/`Selection`/
  `ClipboardEvent` + `DataTransfer`），结果写入 `window.__CG_RESULTS__`。

### 3. 无头浏览器核验（如本机装有 Chrome）

```bash
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  --headless=new --disable-gpu --dump-dom \
  "http://127.0.0.1:8123/tests/browser-test.html" | grep -E "全部通过|存在失败"
```

## 关键不变量（每组用例均断言）

1. `授权输出.length ≤ 实际获准选区长度（end-start）`；
2. 授权输出不匹配 `/nid-\d{4}/`，且不含任何私有 run 文本；
3. 授权输出是 `Range` 实际选区文本的子序列（无外扩、无造字）；
4. 正/逆向选区输出逐字符相等；
5. 朴素对照超额 = `headPad + tailPad`，32 组合计 278；
6. 不切断 emoji 代理对；折叠选区输出空串；公开换行/空格按交集保留。
