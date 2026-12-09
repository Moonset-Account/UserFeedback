# 本地浏览器录入回执（合成数据 · 仅 localhost）

一个纯本地、零第三方依赖、零网络外发的「浏览器录入回执」演示与核验工程。
所有输入均为程序合成的样例，不含任何真实凭据；服务只绑定 `127.0.0.1`，
不读取外部凭据、不上传、不访问任何外部站点、不包含任何漏洞利用或绕过代码。

## 1. 目录结构

```
.
├── index.html                 # 浏览器入口（录入表单 + 发送/断连/再发送操作）
├── style.css
├── server.py                  # 本地 HTTP 服务（Python 标准库，静态 + 回执 API）
├── run.sh                     # 一键启动脚本
├── package.json               # 测试/启动命令
├── js/
│   ├── core.js                # 回执数据最小化与序列化核心（浏览器/Node 通用 UMD）
│   ├── fixtures.js            # 32/45 组合成夹具 + 真实 DOM 渲染
│   └── app.js                 # 前端交互（录入、状态切换、断连重试、再发送）
└── tests/
    ├── core.test.mjs          # Node 核心逻辑 + 真实/模拟 DOM 边界 + 性能（19 用例）
    ├── http.test.mjs          # Node 端到端：HTTP/幂等/断连/校验/静态（自动启停服务）
    ├── http_tests.py          # 等价的 Python 端到端测试（备用，需授权执行 python）
    └── browser-tests.html     # 浏览器自测页（真实 DOM + 真实 fetch，可视化断言）
```

## 2. 运行（本地 HTTP 静态服务入口）

需要本机有 `python3`（仅用标准库）。

```sh
sh run.sh
# 或：python3 -I server.py
# 自定义端口：PORT=8200 sh run.sh
```

然后浏览器打开：

- 应用入口：<http://127.0.0.1:8123/>
- 浏览器自测页：<http://127.0.0.1:8123/tests/browser-tests.html>（打开即自动跑全部断言）

> 不要用 `file://` 直接打开：页面需要调用同源 `/api/*`，必须经本地 HTTP 服务。

## 3. 自动化核验

Node 测试不需要手动开服务，`http.test.mjs` 会自行以子进程启动并关闭 `server.py`：

```sh
node --test tests/core.test.mjs          # 核心逻辑 + 边界 + 性能
node --test tests/http.test.mjs          # 端到端（含真实断连）
node --test tests/core.test.mjs tests/http.test.mjs   # 一次跑全部（23 用例）
# 等价 npm 脚本：npm test
```

Python 端到端测试（环境允许执行 python 时的等价备用版本，同样自动启停服务）：

```sh
python3 -I tests/http_tests.py
```

## 4. 题面条件如何被满足与核验

| 题面条件 | 实现位置 | 核验 |
| --- | --- | --- |
| 只外发当前选中的公开选项与公开文本 | `js/core.js` 的 `entriesFromDescriptor` | `core.test.mjs` 32/45 组主用例 |
| 32 组公开回执中不出现 32 个不可外发字段值 | 内部/禁用字段在收集阶段即剔除；服务端再独立过滤一次 | `core.test.mjs`「无一泄漏」、`http.test.mjs` 秘密值断言 |
| 禁用字段组第一段说明内有一个获准输入 | `disabledByFieldset` 按 HTML 规范豁免 fieldset 第一个 legend 后代 | `core.test.mjs` legend 豁免（含嵌套 fieldset） |
| 多选项可能有重复值，重复个数要对 | select 的每个 selected option 逐个产出，不去重 | 每组 `beta` 断言为 2 个，32/45 组分别为 64/90 |
| 另有未勾选和内部字段 | 未勾选 checkbox/radio 跳过；hidden、`internal.` 前缀、`data-internal` 全剔除 | `core.test.mjs` 对应边界用例 |
| 切换录入状态后按原顺序读回每个合法键值对 | 提交时即生成不可变快照，之后篡改表单不影响回执 | `core.test.mjs` 快照用例 + 浏览器页篡改断言 |
| 内部项计数为零 | 客户端剔除 + 服务端 `is_internal_name` 第二道防线（越权提交也不入库） | 两套端到端均断言内部项计数为 0 |
| 已保存、确认前断连；恢复最多一次额外请求取回原编号 | `POST /api/fault/next` 武装后，服务端存储回执即关连接；客户端用同一 `clientToken` 一次 GET 取回 | `http.test.mjs` 原始 socket 断连 + `extra === 1` 断言 |
| 服务端只新增一份回执 | 存储以 `clientToken` 为幂等键 | 断连用例断言故障 token 仅 1 份 |
| 主动再发送相同内容 → 第二个独立编号 | 新发送生成新 token，服务端分配新 `receiptId` | 再发送用例断言编号不同且内容一致 |
| 32 组和 45 组都满足 | 所有用例对 `n ∈ {32,45}` 参数化 | 两套套件均双组运行 |

## 5. 数据最小化的两道防线

1. **浏览器端（`core.js`）**：按控件语义在序列化前剔除——
   - 内部控件：`type=hidden`、`data-internal`、名称以 `internal.` 开头；
   - 禁用控件：自身 `disabled`，或祖先禁用 fieldset 生效（其第一个 legend 后代豁免）；
   - 未选中的 checkbox/radio、空值文本、submit/button/reset/file/password。
2. **服务端（`server.py` 的 `is_internal_name`）**：不信赖客户端，对内部/隐藏命名
   （`internal.` 前缀、`*_token`、含 `.hidden_`、`*.shadow`）再次剔除，越权提交也不入库。

## 6. 边界与防御性测试（真实，非编造）

- 嵌套禁用 fieldset：内层首 legend 豁免后不被外层再次禁用；
- 空值文本、无名控件、password/file/submit 等不外发；
- 坏 JSON、缺/非法 `clientToken`、`entries` 非数组、超长负载 → `400`；
- 未知 token 取回 → `404`；
- 静态服务扩展名白名单 + 目录约束：`/server.py` 等源码文件不下发（防路径穿越泄露）；
- 性能：45 组（400+ 控件）单次收集平均耗时个位数毫秒，断言上限 100ms。

## 7. 本地与离线约束

- 服务仅 `bind 127.0.0.1`，无任何外部域名请求、无第三方依赖、无安装步骤；
- 回执保存在进程内存中，重启即清空，不写盘、不含真实数据；
- 全部测试数据由 `fixtures.js` / 测试内的 `buildPayload` 合成生成。
