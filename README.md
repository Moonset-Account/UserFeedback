# 折页编辑器（按历史位置分包的正/背/套印视图）

一条公开路径通过地址片段分享三种视图，浏览器前进/后退在各历史位置间切换：

| 地址片段 | 视图 | 加载的脚本模块 |
| --- | --- | --- |
| `#/front` | 正面 | `js/front.js`（12 KiB）+ `js/ruler.js`（4 KiB） |
| `#/back` | 背面 | `js/back.js`（12 KiB）+ `js/ruler.js`（4 KiB） |
| `#/overlay` | 套印对照（两面并排、只读） | 三个模块全部 |

## 设计要点（对应题面问题）

1. **冷开背面不再预载正面脚本**：`index.html` 是不含任何视图专用标记的中性外壳，
   正/背面模块只在路由命中时通过动态 `import('./js/front.js' | './js/back.js')` 拉取；
   冷开 `#/back` 的网络里只有 `ruler.js` + `back.js`，合计 **16 KiB**。
2. **返回历史位置不再闪正面标尺**：每次渲染先把主区域重置为通用“正在载入版式…”占位，
   模块就绪后才挂载目标视图；并用递增序号丢弃过期渲染。任何路由都不会短暂露出上一个视图。
3. **每个历史位置独立的版式与开关值**：`history.pushState` 时把该位置的
   `{ view, switches }` 写入 `history.state`；开关变化用 `replaceState` 原地更新；
   `popstate`（前进/后退）直接按该位置保存的状态渲染，开关值互不串扰。
4. **预算口径（仅统计外部 JS 模块的传输字节，HTML/CSS 不在题面预算内）**：
   - 冷开背面到首次可编辑：`ruler.js` 4 KiB + `back.js` 12 KiB = **16 KiB**
   - 随后往返三种视图：再加 `front.js` 12 KiB，模块缓存去重，总计 **28 KiB**
   - 三个文件用块注释做确定性体积对齐，`wc -c` 与 CDP `Network.responseReceived`
     的 `content-length` 实测均为精确 4096 / 12288 / 12288 字节。

## 目录结构

```
index.html          中性外壳 + 内联路由/历史状态引导（不静态引用视图模块）
css/app.css         全部样式
js/ruler.js         共享标尺与开关组（精确 4 KiB）
js/front.js         正面版式（精确 12 KiB）
js/back.js          背面版式（精确 12 KiB）
scripts/serve.mjs   零依赖 localhost 静态服务
scripts/size-pad.mjs  把三个模块幂等填充到精确 KiB
scripts/check-sizes.mjs 静态预算核验
scripts/e2e.mjs     真实 Chrome（CDP）端到端测试
```

## 本地运行（只监听 127.0.0.1，不联网）

```bash
node scripts/serve.mjs
# 然后浏览器打开：
#   http://127.0.0.1:8123/#/front
#   http://127.0.0.1:8123/#/back
#   http://127.0.0.1:8123/#/overlay
#
# 浏览器内自测页（无需 Node，页面上直接显示通过情况）：
#   http://127.0.0.1:8123/tests/browser.html
```

也可用 Python：`python3 -m http.server 8123`，再访问上述地址。

## 测试与核验

```bash
node scripts/size-pad.mjs     # 幂等对齐体积（修改模块源码后重新执行）
node scripts/check-sizes.mjs  # 静态核验 4/12/12 KiB 与 16/28 KiB 预算
node scripts/e2e.mjs          # 启动 headless Chrome 做真实浏览器端到端测试
# 或一次跑完：
npm test
```

`e2e.mjs` 全部使用合成输入与 localhost，零第三方依赖、零联网安装，覆盖：

- 冷开背面网络仅 `ruler.js + back.js`、恰 16 KiB、无 `front.js`；
- 公开样例：背面开关选 7 → 进套印 → 返回背面，开关仍为 7；往返总量恰 28 KiB、每模块只传一次；
- `back → overlay → back` 全程无 `rendered:front` 事件、DOM 无正面表面残留（不闪正面标尺）；
- 正面设 3、背面设 8 后前进/后退，每个历史位置还原各自版式与开关值；
- 边界：未知片段回退正面、手工改写 `location.hash` 被采纳为新历史位置；
- 边界：快速连续切换三次后稳定停在最后请求的视图（竞态保护）；
- 冷开套印：加载全部三个模块、两面并排、开关只读。
