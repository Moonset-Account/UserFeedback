# 企业手册导出 · 32 组锚点修复与三零回放核验（本地合成实现）

> 本题严格按飞书原始题面在独立空工作区实现，不改写题面。题面原文：
>
> 「企业手册的公开节选允许链接到同一次导出中存在的锚点。样例导出的 32 条可点击书签都找不到各自对应的正文。重复标题、百分号编码的中文标识和不同文档里的同名锚点同时出现时，每条保留链接都必须指向原业务目标。被裁掉的章节只保留链接文字，其地址不能出现在公开副本里。回放 32 组目录项，要求错指、失效的可点击链接和内部地址残留数均为零。」

本仓库用**随题合成的虚构样例**（3 份文档、32 组目录项、6 个裁撤章节）完整实现该题面：
一个零依赖的锚点修复引擎、一个会把公开副本构建到 `dist/public/` 的构建器、
一个可通过本地 HTTP 打开的「修复回放核验台」，以及 Node 单元/边界/端到端测试与真实 Chrome DOM 核验。

**全部输入均为合成数据；只访问 `127.0.0.1`/`localhost`；不联网安装、不访问外部目标、不读取凭据、不上传。**

---

## 1. 最快开始（只需 Node.js ≥ 18，无需 `npm install`）

```bash
# 1) 由合成样例构建公开副本到 dist/public/（内置三零门禁，不达标会拒绝写出）
node tools/build-public.mjs

# 2) 启动仅绑定 127.0.0.1 的零依赖静态服务（默认 8080，可用 PORT=8123 改端口）
node tools/serve.mjs
#   或： npm run serve
```

浏览器打开：

| 入口 | 地址 | 说明 |
| --- | --- | --- |
| **修复回放核验台（主入口）** | <http://127.0.0.1:8080/> | 实时回放 32 组、六项计数、逐行明细、真实 DOM 核验按钮、公开副本 iframe 预览 |
| 浏览器内测试页 | <http://127.0.0.1:8080/test/browser-tests.html> | 真实 Chrome/浏览器内跑 7 项断言（含 DOMParser + getElementById） |
| 生成的公开副本 | <http://127.0.0.1:8080/dist/public/index.html> | 交付物：32 项目录，26 个修复锚点链接 + 6 个纯文字裁撤项 |
| 公开文档页示例 | <http://127.0.0.1:8080/dist/public/documents/hr-policy-compendium.html> | 重复标题「考勤制度」的两个唯一锚点 |

> 也可以用 `python3 -m http.server 8080` 在仓库根目录起静态服务（先执行一次 build）。
> 不要用 `file://` 直接打开核验台——ES 模块与 `fetch` 需要 HTTP 环境，这正是题面要求「本地 HTTP 静态服务打开」的原因。

## 2. 一键核验（推荐）

```bash
npm run verify
# 等价于：
npm run build && npm test && node tools/replay.mjs && node tools/residue-check.mjs && node tools/browser-check.mjs

# 或纯 shell：
bash scripts/verify.sh
```

单独运行：

| 命令 | 作用 | 已验证结果 |
| --- | --- | --- |
| `npm test` | `node --test` 运行 28 个测试（引擎单元/边界 + 32 组回放 + CLI/服务器/Chrome 集成） | **28 pass / 0 fail** |
| `node tools/replay.mjs` | 打印 32 行逐组判定与三零汇总，非零退出码 | `REPLAY_OK`，三项均 `0 ✓ ZERO` |
| `node tools/residue-check.mjs` | 递归扫描 `dist/public` 全部文本产物的内部地址残留 | `RESIDUE_OK`，残留数 `0` |
| `node tools/browser-check.mjs` | 启动服务 + 本机 Chrome headless 校验两个页面标记 | `ALL_BROWSER_TESTS_PASSED (7/7)`、`WORKBENCH_REPLAY_OK` |
| `node tools/screenshot.mjs` | 可选：截图到 `verification/screenshots/` 供人工目视 | 4 张 PNG 已生成 |

找不到 Chrome/Chromium 时 `browser-check` 与 `screenshot` 会打印 `SKIP` 并以 0 退出；
主验收（Node 28 测试 + CLI 回放 + 磁盘残留扫描）不依赖浏览器。

完整实跑记录见 [`VERIFICATION.md`](VERIFICATION.md)，截图见 `verification/screenshots/`。

---

## 3. 三个零指标的口径（回放 32 组）

数据来源：`data/sample-export.json`（原始样例导出，含 32 条原始书签地址）与
`test/expectations.json`（独立预言机，给出每组的原业务目标 `docId/blockId` 或裁撤标记）。

1. **错指 misdirected = 0**：每条目录项经引擎解析出的目标块必须与预言机一致。
   - 保留项：`status=linked` 且 `docId + blockId` 完全相等；
   - 裁撤项：必须 `status=cut` 且 `cutSectionId` 一致。
2. **失效的可点击链接 brokenClickable = 0**：公开模型中 26 个 `<a href>` 的目标文件必须存在于产物中，
   且按浏览器片段规则（百分号解码后）能在该文档实际 HTML 的 `id` 集合 / 真实 DOM `getElementById` 中命中。
3. **内部地址残留 internalAddressResidue = 0**：对 `dist/public/**` 全部文本文件扫描：
   - 6 条裁撤条目的**原始地址精确串**不得出现；
   - 通用形态正则：绝对 `http/https/file/feishu/...://` URL、`IPv4:端口`、
     内部令牌（`DOC-TOKEN-*`/`SYN-TOKEN-*`/`HR-SECRET-*`）、`/Users/...` 路径。

扫描器与回放共用 `src/verify.js`，Node 测试、CLI、浏览器页面三处同一套规则。

---

## 4. 32 组目录项覆盖矩阵（回放顺序即 `toc.no`）

| # | 目录文字 | 同时压测的难点 | 原业务目标 / 公开形态 |
| --: | --- | --- | --- |
| 1 | 星澜科技员工手册（公开节选） | ASCII 锚点、文件限定 | `dh-handbook/blk-a-title` → `employee-handbook.html#handbook-home` |
| 2 | 概述 | **跨文档同名锚点 A**、编码中文 | `dh-handbook/blk-a-ov`（正文 id 为编码 `%E6%A6%82%E8%BF%B0`） |
| 3 | 第一章 总则 | 常规章节 | `blk-a-ch1` → `#chapter-1` |
| 4 | 1.3 术语与定义 | 小写十六进制编码 vs 正文大写编码 | `blk-a-04` → `#术语与定义` |
| 5 | 2.2 新员工入职指引 | 原始中文片段 | `blk-a-07` |
| 6 | 2.3 试用期与转正 | **书签双次编码** vs 正文单次编码 | `blk-a-08` |
| 7 | 3.3 请假审批流程 | 书签编码 vs 正文原始中文 | `blk-a-12` |
| 8 | 4.2 发薪与个税 | 绝对导出 URL 改写为同导出相对链接 | `blk-a-16`（从 `export.starlan.test/.../employee-handbook.html#payroll-tax` 改写） |
| 9 | 5.3 保密义务 | **文档令牌作用域**（`DOCTOKEN-HB-0001`） | `blk-a-21` |
| 10 | 7.2 生效与修订 | 常规 | `blk-a-28` |
| 11 | 8.1 调薪记录 | **裁撤章节 1**：仅文字 | `cut-a-salary`；原始内网地址不进公开副本 |
| 12 | 9.1 投诉记录 | **裁撤章节 2**：`feishu://` 令牌地址 | `cut-a-complaint` |
| 13 | 人力资源制度汇编 | 文档标题 | `dh-hr/blk-b-title` |
| 14 | 概述 | **跨文档同名锚点 B**：裸 `#概述`，靠目录组定域 | `dh-hr/blk-b-ov`（不允许跳到员工手册的「概述」） |
| 15 | 第一编 招聘与配置 | 常规 | `blk-b-p1` |
| 16 | 入职材料清单 | 小写编码中文 | `blk-b-05` |
| 17 | 第三编 考勤与休假 | 重复标题父章 | `blk-b-p3` |
| 18 | 考勤制度 | **重复标题①**（原始 href 与 #21 完全相同），路径消歧 | `blk-b-kq1`（第三编）→ `#考勤制度` |
| 19 | 假期类型与天数 | 常规 | `blk-b-09` |
| 20 | 第七编 外包与驻场管理 | 重复标题父章 | `blk-b-p7` |
| 21 | 考勤制度 | **重复标题②**，路径消歧 + 公开 id 加 `--occ2` 保唯一 | `blk-b-kq2`（第七编）→ `#考勤制度--occ2` |
| 22 | 沟通与申诉渠道 | 常规 | `blk-b-25` |
| 23 | 晋升名单与评审记录 | **裁撤章节 3**：文档令牌 URL | `cut-b-promotion` |
| 24 | 外包考勤明细台账 | **裁撤章节 4**：`127.0.0.1:9123` 端点 | `cut-b-outsource` |
| 25 | 信息安全与办公规范 | 第三份文档标题 | `dh-it/blk-c-title` |
| 26 | 概述 | **跨文档同名锚点 C**：书签双次编码 | `dh-it/blk-c-ov` |
| 27 | 第一章 账号与访问 | 常规 | `blk-c-ch1` |
| 28 | 密码与多因素认证 | 编码中文标识 | `blk-c-03` |
| 29 | 第二章 设备与网络 | 常规 | `blk-c-ch2` |
| 30 | 远程办公接入 | 常规 ASCII 锚点 | `blk-c-07` |
| 31 | 附录C 安全事件处置台账 | **裁撤章节 5**：`file:///srv/...` 路径地址 | `cut-c-ledger` |
| 32 | 附录D 客户数据分级清单 | **裁撤章节 6**：带令牌查询串的 URL | `cut-c-data` |

合计：保留链接 26（`#1–10、13–22、25–30`），裁撤纯文字 6（`#11、12、23、24、31、32`）。

---

## 5. 实现架构与数据流

```
data/sample-export.json        合成原始导出：3 文档正文块(含 cut 标记) + 6 裁撤清单 + 32 条原始书签
test/expectations.json         独立预言机：32 组原业务目标
        │
        ▼
src/anchor-repair.js           纯引擎（浏览器/Node 共用，零依赖）
  ├─ normalizeAnchorKey()      多轮容错百分号解码（单/双码、大小写混用、畸形不抛错）+ NFKC + 去空白
  ├─ buildAnchorIndex()        按文档建立锚点键索引（正文 id 可能是 ASCII / 原始中文 / 编码中文）
  ├─ resolveEntry()            作用域判定（文件名别名 → 文档令牌 → 目录组）→ 键匹配
  │                             → 同键多个时用 tocPath 层级评分消歧；无法唯一则 ambiguous，绝不乱指
  ├─ assignPublicIds()         文档内公开片段 id 唯一化（重复键追加 --occN）
  └─ renderPublic*()           序列化最小公开 HTML（转义所有文本；链接只铸同导出相对地址）
        │
        ├─ tools/build-public.mjs  → dist/public/（index.html + documents/*.html + assets + replay-report.json）
        ├─ tools/replay.mjs        → 32 行回放报告 + 三零退出码
        └─ src/verify.js           → verifyExport() 对照预言机 + checkPublicLinks() + scanResidue()
        │
        ▼
index.html + app.js + styles.css   核验台（fetch 样例/预言机，浏览器内复跑同一引擎）
test/browser-tests.html + src/browser-checks.js  真实 DOM（DOMParser/getElementById）7 项核验
tools/serve.mjs / browser-check.mjs / screenshot.mjs  本地静态服务 / Chrome 实测 / 截图
test/*.test.js                     node:test：16 引擎用例 + 7 回放用例 + 5 CLI/服务器/浏览器集成用例
```

关键设计取舍：

- **解析与发布分离**：引擎只负责把「脏书签」解析到业务块；公开地址由 `buildPublicToc` 重新铸造为
  `documents/<file>#<encodeURIComponent(publicId)>`，原始 `rawHref` 永远不进入公开模型/产物。
- **宁可不链接，不可错指**：解析失败/歧义的条目在公开模型中降级为纯文字并由回放拦截；
  本样例 32 组全部确定性解析（26 链接 + 6 裁撤），无 ambiguous。
- **数据最小化**：公开 HTML 只含导航与正文；`replay-report.json` 只含计数与安全 href，
  不含 `rawHref`、诊断原文或任何内部地址；裁撤正文块带 `visibility:"cut"`，序列化时直接过滤。
- **防御性**：所有动态文本经 `escapeHtml`；静态服务器限定 `127.0.0.1`、做路径归一化与 root containment、
  发送 `X-Content-Type-Options: nosniff` / `Referrer-Policy: no-referrer`、`Cache-Control: no-store`。

## 6. 测试清单（真实正常 + 边界条件）

- `test/engine.test.js`（16）：编码归一化矩阵、双次编码、畸形 `%E0%ZZ`/`%`、href 解析、路径评分；
  内联合成小夹具覆盖裸片段定域、重复标题消歧、**路径无法区分时返回 ambiguous**、未知锚点/未知作用域 unresolved、
  无片段落到文档标题、裁撤短路；HTML 转义；公开 id 唯一性（`考勤制度--occ2`）；残留扫描正反例；2000 次性能（≈0.16 ms/次）。
- `test/replay.test.js`（7）：32 项结构、三零深比较、三条难点轴目标锁定、26 链接形态与渲染命中、
  6 裁撤文字保留且地址不入产物、内存残留为 0、**磁盘 `dist/public` 全量残留扫描**。
- `test/cli.test.js`（5）：以子进程真实运行 `replay`/`residue-check`/`build-public`（断言退出码、
  `REPLAY_OK`/`RESIDUE_OK`、产物中 26 链接/6 纯文字与报告计数）、静态服务器 200/404/JSON 与编码穿越拒绝、
  调用 `browser-check` 完成真实 Chrome 双页面核验。
- `test/browser-tests.html`：浏览器内 7 项（逻辑回放、三零、归一化边界、26 锚点 DOM 命中、6 裁撤纯文字、残留扫描）。

## 7. 合规与边界声明

- 样例中的公司名、人名相关内容、主机名（`*.starlan.test`）、`127.0.0.1:9123`、`DOC-TOKEN-*` 等均为
  RFC 2606 保留域 / 回环 / 虚构令牌，仅作为被修复与被清理的**字符串输入**；程序不会请求这些地址。
- 不包含任何真实凭据、真实文档令牌或外部站点映射；未安装任何依赖（`package.json` 无 dependencies）。
- 本仓库只做本地前端功能、性能与防御性数据最小化验证；不包含、也不测试任何漏洞利用、过滤绕过、入侵或规避。
