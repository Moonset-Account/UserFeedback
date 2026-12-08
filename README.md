# 惰性表单片段合并 · 公开预览（本地合成数据）

## 背景与问题

多个供应商各自交付一份惰性表单说明片段，每个片段都把自己的首个字段命名为
`q`（`id="q" name="q"`）。把这些片段原样拼到同一页后，文档中出现多个重复
`id="q"`，浏览器只会把 `<label for="q">` 关联到文档中的**第一个**同 id 元素：
点击后半页任意片段的标签，焦点都会错误跳到前一份表单的输入框。

本项目在**完全本地、仅合成数据、无外部请求**的前提下实现修复与核验：

1. **标签聚焦本片段输入框**：对每个片段做作用域化重写，id/name 形如
   `p<页码>-<片段id>-<原始id>`（例：`p0-vendor07-q`），`label[for]`、
   `aria-describedby` 同步重写，全部控件 id/name 全局唯一。
2. **辅助说明先后保持**：每个片段的两条辅助说明按 `data-order` 升序
   （1 → 2）输出，顺序不被合并过程打乱。
3. **私有校验备注不出现**：`[data-private]` / `.private-note`
   （含输入框上的 `data-private-regex` 私有属性）在 `<template>` 惰性解析阶段
   即被移除，只计数、不进入描述对象与 DOM；公开预览的 `innerHTML` 中不存在
   任何私有文本。
4. **规模与跨页隔离**：32 片段（64 控件、128 条说明）id 全部唯一；改名冲突
   扩展到 45 片段时按每页 15 个分页，页码进入作用域前缀，且非当前页节点
   直接脱离文档，标签关联不可能串到邻页。

## 目录结构

```
index.html                  演示入口（三个场景页签）
src/
  merger.js                 纯逻辑合并核心（无 DOM 依赖，可被 Node 单测）
  renderer.js               浏览器 DOM 层：template 解析、安全渲染、naive 复现
  fixtures.js               全部为本地合成片段数据（32 与 45 两套）
  app.js                    演示页交互（页签、分页、状态面板）
  styles.css
tests/
  node-tests.mjs            Node 纯逻辑测试（14 项，零依赖）
  core-tests.html/.js       同一套 14 项核心断言的浏览器版（无法跑 Node 时用）
  browser-tests.html        浏览器测试入口（直接用浏览器打开即可看结果）
  browser-tests.js          真实 DOM 行为测试（21 项，零依赖）
scripts/
  static-server.mjs         仅绑定 127.0.0.1 的零依赖静态服务
  verify.sh                 一键核验：Node 测试 + headless Chrome DOM 测试
```

## 运行方式

### 1. 启动本地静态服务

```sh
npm run serve
# 或：node scripts/static-server.mjs 8123
```

浏览器打开：

- 演示页：<http://127.0.0.1:8123/index.html>
- 浏览器测试页：<http://127.0.0.1:8123/tests/browser-tests.html>
- 核心逻辑测试页：<http://127.0.0.1:8123/tests/core-tests.html>

> 必须通过 http（localhost）访问，因为页面使用 ES module；
> 服务只监听 `127.0.0.1`，不监听外网网卡。

### 2. 一键自动化核验

```sh
npm run verify
# 等价：sh scripts/verify.sh
```

脚本依次执行：

1. `node tests/node-tests.mjs` —— 纯逻辑测试（正常 + 边界 + 32/45/200 规模）；
2. 启动临时端口的本地静态服务；
3. 用本机已安装的 Google Chrome 以 headless 方式打开测试页，
   通过 `--dump-dom` 读取页面写入的 `BROWSER_TESTS_PASS n/n` 标记判定结果。

全程不安装任何依赖、不访问 localhost 以外的地址。

### 3. 单独运行 Node 测试

```sh
node tests/node-tests.mjs
```

## 测试覆盖（均为真实断言，无 mock 焦点）

**Node 层（14 项）**：双 `q` 片段重写唯一、`labelFor` 一致、辅助说明排序、
私有备注剥离计数与文本零泄漏、单片段/空集合/无说明片段等边界、缺 id 字段
显式报错、`scopeId` 特殊字符归一化、32 片段 64 控件唯一、45 片段三页跨页
唯一（`p0-/p1-/p2-` 前缀）、200 片段压力。

**浏览器层（21 项）**：真实 `label.click()` 后校验
`document.activeElement === label.control` 且焦点停留在本片段；64 个标签
逐一点击；辅助说明 DOM 顺序；`[data-private]` 与私有文本在渲染后 DOM 中
不存在；`aria-describedby` 引用节点真实存在；45 片段翻页后旧页节点脱离
文档、各页焦点前缀正确、来回翻页不串页；naive 原样拼接复现“点第 4 份标签
焦点跳到第 1 个 q”的原始缺陷；空集合空态；200 片段压力下逐标签焦点核验；
32/45 片段渲染耗时阈值（200 ms）。

## 数据与边界声明

- 所有片段均由 `src/fixtures.js` 合成，无真实供应商、用户或凭据信息。
- 不包含、也不测试任何漏洞利用、过滤绕过、入侵或规避逻辑；
  `scopeId` 的字符归一化属于防御性命名，不做绕过验证。
- 无构建步骤、无第三方依赖、无网络安装；离线可用。
