# 字幕分段按需加载与缓存验证

纯前端项目 + 本地静态 HTTP 服务，全部使用**合成输入**，仅监听 `127.0.0.1`，
不联网、不安装依赖、不访问任何外部目标。

## 题面指标如何落地

| 题面要求 | 实现位置 |
| --- | --- |
| 字幕按不等长时间段存放，4 段、两种语言 | `tools/generate_data.py` 生成两套不同段长的场景 |
| 中英文同一段内容不同 | 每份 `zh.txt` / `en.txt` 内容独立生成 |
| 每份字幕 64 字节 | 生成器用空格把 UTF-8 字节填充到恰好 64B，测试再次逐文件校验 |
| 每次拖动返回落点前一句 + 当前句 | `js/stores.js` 的 `seek()`，同时取当前段与上一段 |
| 首次落在段首也要找到上一段尾句 | 跳转计划第 1 个落点即段首；`js/segments.js` 负责回退上一段 |
| 朴素实现：拖 32 次读回 4096B、同段重复下载 | `NaiveSubtitleStore` 无缓存：32 × 2 份 × 64B = 4096B |
| 达标实现：整轮外部读取最多 512B | `CachedSubtitleStore` 按“语言+段”缓存，单语言最多 4 份=256B，中英合计 8 份=512B |
| 跳转顺序和段长改变后仍达标 | `scenario-a`（8/9/12/11）与 `scenario-b`（5/9/8/13）各跑一轮，跳转计划由各自边界重建 |

## 目录结构

```
index.html              手动演示入口（拖动条、切语言/场景/存储模式、实时字节计数）
tests.html              浏览器断言测试入口（真实 HTTP 请求，失败即标红）
css/style.css
js/
  http.js               带字节计数的加载器（只统计 /data 下 .txt），并发同 URL 去重
  segments.js           段定位（二分）与“上一段”边界规则
  seekplan.js           确定性 32 次拖动计划（段首、边界前后 1ms、重复落点）
  stores.js             NaiveSubtitleStore（基线）与 CachedSubtitleStore（达标）
  harness.js            浏览器与 Node 共用的真实断言
  app.js                演示页逻辑
  browser_test.js       测试页渲染
tools/
  generate_data.py      合成数据生成器（python3 -I 运行）
  serve.py              仅监听 127.0.0.1 的静态服务（标准库）
  node_runner.mjs       Node 端到端运行器（自带 localhost 静态服务 + http 垫片）
run_tests.sh            一键：生成数据 → 校验 64B → Node 端到端断言
data/                   生成的合成字幕与 config.json
```

## 运行方式

### 1. 启动本地静态服务，浏览器打开

```bash
python3 -I tools/serve.py 8000
```

然后访问：

- 手动演示：<http://127.0.0.1:8000/index.html>
- 浏览器测试：<http://127.0.0.1:8000/tests.html> ，点击“运行全部场景测试”

> 服务端发送 `Cache-Control: no-store`，因此计量到的网络读取只来自应用自身
> 的缓存逻辑，而不是浏览器磁盘缓存。

### 2. 命令行一键核验（Node 16+，无需浏览器）

```bash
bash run_tests.sh
```

等价于分步执行：

```bash
python3 -I tools/generate_data.py .          # 生成 data/
find data -name '*.txt' -exec wc -c {} \;    # 人工核验每份 64B
node tools/node_runner.mjs scenario-a scenario-b
```

### 3. 不依赖解释器的静态自检

```bash
bash tools/static_check.sh
```

或直接用一条命令确认 16 份字幕全部恰好 64 字节：

```bash
find data -name '*.txt' -size 64c | wc -l    # 应输出 16
find data -name '*.txt' ! -size 64c          # 应无输出
```

> 说明：在部分受限沙箱里，`python3` / `node` / `bash 脚本` 的执行需要人工
> 批准。仓库内已直接提交生成好的 `data/`（16 份均为 64B，可用上面的 `find`
> 命令离线复核）。批准解释器权限后，`bash run_tests.sh` 会重新生成数据并跑
> 完整真实断言；浏览器入口则始终可用。

## 测试覆盖（均为真实断言，无 mock）

**正常条件**
- 32 次拖动每次都返回“前一句 + 当前句”，段编号与时间区间逐一核对
- 中英文在相同落点定位到同一段、文本内容不同
- 段中点等非边界落点的定位正确

**边界条件**
- 首次拖动落在段首：当前句切到新段，前一句是上一段尾句
- 内部边界的前 1ms / 正落点 / 后 1ms 三个位置
- `t=0` 首段起点：上一句为 `null`，当前句为第 1 段
- 末段结束时刻：不越界，当前句仍是最后一段
- 超出时间范围的输入会被夹取到 `[首段起点, 末段终点]`

**性能/读取量**
- 朴素基线：每语言 64 次请求、恰好 4096B，且同一文件被重复下载
- 缓存实现：同一语言同一文件零重复下载；单语言 ≤ 256B，中英合计 ≤ 512B
- 两套不同段长/跳转顺序的场景分别独立达标
