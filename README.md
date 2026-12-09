# 字样展牌 —— 本地合成展区 fixture

按题面实现的两个展区：一区交替使用两种覆盖大写 A 的字样，另一区交替使用
第一种 A 与数字 0。每个展区只声明并取回自己的两个字体文件。

## 运行

需要 Node（用于静态服务）与 Python 3 + Playwright（用于测试）。

```sh
# 1) 启动本地静态服务（仅监听 127.0.0.1），默认端口 8801
node scripts/serve.js site 8801
# 打开 http://127.0.0.1:8801/
```

也可用任意静态服务，例如 `python3 -m http.server 8801 --bind 127.0.0.1 --directory site`。
但 `python3 -m http.server` 不带不可变缓存头；`scripts/serve.js` 会为字体文件发
`Cache-Control: public, max-age=31536000, immutable`，因此重复切换不会重复取回字体。

浏览器入口：

- 甲展区（A1 / A2 交替）：<http://127.0.0.1:8801/index.html?zone=alpha&labels=24&swap=0>
- 乙展区（A1 / 数字 0 交替）：<http://127.0.0.1:8801/index.html?zone=beta&labels=24&swap=0>
- 37 个标签并调换首次出现的字样：把 `labels=37&swap=1` 加到 URL。

## 生成字样

三套字体是合成 fixture，由 `fontTools` 生成（已提交在 `site/fonts/`，可重新生成）：

```sh
python3 -I scripts/make_fonts.py site/fonts
```

| 文件 | 字样族 | 指定字形 | 20px 行进宽度 |
| --- | --- | --- | --- |
| `exhibit-a1.ttf` | Exhibit A1 | `A` | 11px（advance 550 / upem 1000） |
| `exhibit-a2.ttf` | Exhibit A2 | `A` | 15px（advance 750 / upem 1000） |
| `exhibit-b.ttf`  | Exhibit B  | `0` | 9px（advance 450 / upem 1000） |

## 页面行为

- 展牌文本只用所选字样的字形，`font-size: 20px`、`letter-spacing: 0`、
  关闭 kerning 与连字，因此每个标签的 `Range` 宽度应等于该字样的行进宽度。
- 只为本展区的两个字样注册 `@font-face`；第三个字样既不注册也不请求。
- 切换只改变每个标签的 `font-family` 与字形，不新增字体请求。字体文件响应数
  保持为 2（或单标签边界下的 1），与切换次数无关。

## 测试

```sh
node --test tests/e2e.test.js
# 或直接：python3 -I tests/run_tests.py
```

`tests/run_tests.py` 会启动仅监听 127.0.0.1 的本地服务、用 Playwright 的
Chromium 打开冷页面，并记录真实的字体请求/响应。覆盖：

- 正常：甲/乙展区 24 标签，逐标签校验字形与测量宽度；切换 30 次后仍一致。
- 网络：24 标签多次切换，字体请求与响应都只有本展区的 2 个文件。
- 37 标签并调换首字样（`swap=1`），甲乙两个展区：仍只有 2 个文件，第三个文件
  从未被取回；首字样为调换后的字样。
- 边界：单标签（`labels=1`）只取回实际显示的那一个字样；切换后才取回另一个，
  第三个仍不出现。
- 性能：每次切换耗时 < 250ms（实测约 1–2ms）。

结果写入 `tests/last-run.json`，退出码 0 表示全部通过。
