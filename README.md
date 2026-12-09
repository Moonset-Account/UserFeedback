# 图册页头图版预取（原始题面实现）

## 题面要求 → 实现对应

| 题面要求 | 实现 |
|---|---|
| 页头在正文到达前预取图版 | `public/index.html` 中 `<link rel="preload" as="image" imagesrcset imagesizes>`，解析 `<head>` 即发请求；正文片段 400ms 后才注入（模拟晚到） |
| 340px 窄栏绿色裁幅 / 700px 宽栏蓝色裁幅 | 断点 768px：`sizes="(min-width: 768px) 700px, 340px"`，与 CSS 布局严格一致；绿 = `plate-green-*`，蓝 = `plate-blue-*` |
| 普通屏与双倍密度屏版本 | 每套裁幅 1x/2x 两档：340/680（绿）、700/1400（蓝） |
| 正文抵达前发出"当前栏宽+密度对应的那一个"获准请求 | 预取与正文使用**同一份** srcset/sizes，浏览器只选中一个候选，只发一个请求 |
| 正文采用同一份图，像素颜色和清晰度匹配 | 正文 `<img>` 的 srcset/sizes 与预取逐字一致，直接复用预取响应；测试读中心像素验证绿/蓝、读 `naturalWidth` 验证 1x/2x |
| 每次冷打开从源站只取一份图像 | 预取响应被正文 `<img>` 复用；服务器对全部响应发 `Cache-Control: no-store`，保证每次打开都是冷打开 |
| 内部校样地址与请求均为零 | 公开 HTML/正文片段不含任何 `internal/proof` 引用；内部校样仅作为源站文件存在于 `public/internal/`，用于核验"零请求" |

## 目录结构

```
server.py                 本地静态服务器（仅 127.0.0.1，记录请求日志，禁缓存）
public/
  index.html              图册公开页（页头预取 + 晚到正文）
  fragment/content.html   正文片段（与预取同一份 srcset/sizes 的 <img>）
  img/                    公开图版：绿 340/680、蓝 700/1400（合成 SVG）
  internal/               内部印前样张（源站存在，公开页不得引用/请求）
  tests/index.html        浏览器自动验收测试
tools/
  make_images.py          重新生成全部合成图版（纯标准库；结果已内置，可不必运行）
  verify_static.py        静态核验（无需浏览器）
  check_log.py            核验请求日志：内部校样请求应为零
requests.log              运行服务器后生成的请求日志
```

图版为本地合成 SVG（纯色 + 1px 棋盘纹 + 档位标注），全部输入均为合成样例。

## 运行

```bash
cd 本目录
python3 server.py 8000              # 启动本地静态服务（仅绑定 127.0.0.1）
```

- 公开页入口： http://localhost:8000/
- 自动测试入口： http://localhost:8000/tests/

## 核验

### 1. 浏览器自动测试（正常 + 边界条件）

打开 http://localhost:8000/tests/ ，页面自动运行并列出 PASS/FAIL：

- 静态：公开 HTML 与正文片段不含内部校样地址；页头恰一个图像预取且与正文 srcset/sizes 逐字一致；srcset 覆盖 340/680/700/1400 四候选。
- 单元边界：视口 767↔768（恰在断点两侧）× dpr 1/2 的候选选择。
- 集成（iframe 精确控制视口 360/767/768/1200px，真实加载公开页）：
  1. 每次冷打开 `/img/` 请求恰为 1 条；
  2. 请求 URL 正是当前栏宽×密度对应候选；
  3. `naturalWidth` 匹配（2x 屏取到 2x 文件，清晰度匹配）；
  4. canvas 读中心像素：窄栏绿、宽栏蓝（颜色匹配）；
  5. 时序：图像 `fetchStart` ≤ 正文片段 `responseEnd`（正文抵达前已发出）；
  6. 无任何 `internal/proof` 请求。

在普通屏（dpr=1）与双倍密度屏（dpr=2，或用浏览器缩放模拟）各运行一遍，覆盖两档密度。

### 2. 手动核验（冷打开单请求）

1. 打开 http://localhost:8000/ ，DevTools → Network 过滤 `img`，勾选 Disable cache，硬刷新：
   窄窗口应只有 `plate-green-*.svg` 一条；窗口拉宽过 768px 后刷新应只有 `plate-blue-*.svg` 一条。
2. 检查服务器日志：

```bash
python3 -I tools/check_log.py requests.log
# 期望：内部校样请求 0 条；每次页面打开对应恰好 1 条 /img/ 请求
```

### 3. 静态核验（无需浏览器）

```bash
python3 -I tools/verify_static.py
# 校验：零内部引用、预取与正文同源、四个图版的尺寸与主色、退出码 0
```

## 说明

- 服务器只绑定 127.0.0.1，不访问任何外部目标；不读取凭据、不上传任何数据。
- 题面只规定普通屏与双倍密度屏两档；dpr>2 的超密度屏不在分档范围内。
- 正文延迟用 400ms `setTimeout` 模拟，便于稳定复现"正文抵达前预取已发出"的时序。
