# 浏览器核验报告（由 scripts/verify-browser.mjs 真实运行生成）

- 生成时间：2026-12-10T17:24:02.089Z
- 浏览器：/Applications/Google Chrome.app/Contents/MacOS/Google Chrome（Chrome/158.0.8127.90）
- 服务地址：http://127.0.0.1:57229
- 入口页套件：12/12 ✅ PASS
- 测试页 iframe 套件：12/12 ✅ PASS
- 未捕获页面异常：0
- 非 localhost 网络请求：0
- 全局帧统计：```json
{
  "fps": 14,
  "sampledFrames": 56,
  "avgFrameMs": 84.22,
  "p95FrameMs": 200,
  "maxFrameMs": 266.7,
  "longFramesOver50ms": 38,
  "bandsReadyMs": 242.5,
  "firstPacketAtMs": 17530.6,
  "settledAtMs": 18001.1
}
```
- 播放 1s 窗口帧率采样：```json
{
  "sampledFrames": 6,
  "fps": 6,
  "avgFrameMs": 147.22,
  "p95FrameMs": 266.7,
  "maxFrameMs": 266.7,
  "longFramesOver50ms": 5
}
```

## 入口页用例明细

- ✅ **样例输入：轨A=64px、轨B=96px，每轨三个指定区间**（79ms） — A rect=64px / B rect=96px；内联 height 与 data-public-height 一致
- ✅ **覆盖数边界矩阵：半开 [start,end)，t=4 → 2**（94ms） — 12 个时刻 × 2 轨全部符合；样例 t=4 覆盖数=2
- ✅ **t=4：[0,4) 结束不计，[4,7) 开始计入，当刻有效为 [2,5)+[4,7)**（1343ms） — DOM 覆盖读数显示 2；边界成员正确
- ✅ **波形包到齐前，6 条静音带已绘制且有真实宽度**（890ms） — 6 条带同步可见；bandsReadyMs=242.5；首个波形包尚未到达
- ✅ **波形包到齐后画布绘制出非透明波形**（919ms） — A/B 各 3/3 包到齐，两块画布均有波形像素，静音带仍为 6 条
- ✅ **核心验收：波形到达前后下一行播放头视口 Y 差 ≤ 1px**（2025ms） — 播放头Y 644.00→644.00（Δ=0.000px）；B底边 Δ=0.000；B带尾 Δ=0.000；CLS窗口=0
- ✅ **离开又回到一轨：选中区间、记忆时刻与覆盖数恢复**（1330ms） — A(选中A-i1,t=0,覆盖1) ↔ B(选中B-i3,t=5,覆盖1) 来回切换均完整恢复
- ✅ **边界跳转按钮、range 与播放头 x 坐标同步**（873ms） — t=2/4/7 跳转后 range、读数、播放头 x、覆盖数全部一致
- ✅ **两轨同名区间（起段/中段/尾段）标识隔离，不串选**（975ms） — 同名区间通过轨道前缀 id 隔离，换轨/点选互不串扰
- ✅ **播放 1 秒 rAF 帧采样：动画循环存活并产出帧间隔统计**（1915ms） — 窗口1s：frames=6，fps≈6，avg=147.22ms，p95=266.7ms，max=266.7ms，>50ms长帧=5
- ✅ **负对照：legacy-flow 旧布局下 A 迟到波形确实把播放头下推 >1px**（3772ms） — 旧布局推挤 ΔY=84.0px（A 64→112，B 96→132）；恢复后偏差 0.000px
- ✅ **window.DTE 公共 API 与就绪钩子完整**（5ms） — 13 个公共方法均可用
