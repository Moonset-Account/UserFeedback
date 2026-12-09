# 多行批注公开片段构建器（本地合成数据）

纯本地静态前端，无第三方依赖、无构建步骤、无任何网络请求。场景：编辑页有
24 个多行批注框，初始装着带“内部底稿”标记的文字；编辑获准把各框替换为同一
公开校样后，读者下载的只读 HTML 节选必须只包含屏上真正可见的文字。

## 目录结构

```
index.html                    编辑页（浏览器入口）
js/proof-data.js              合成底稿、内部标记词表与获准公开校样
js/fragment.js                片段构建纯函数（转义/换行规范化/首换行补偿）
js/app.js                     编辑页交互（载入校样、下载、预览、泄漏检查）
tests/serialization.test.mjs  Node 纯逻辑测试（node --test，14 项）
tests/verify-sample.test.mjs  对落盘样例的独立解析核验（第二套实现，6 项）
tests/browser-tests.html      浏览器真实 DOM 测试页（自动运行，9 项）
tests/browser-tests.mjs       上述页面的测试逻辑
tests/generate-sample.mjs     生成随题合成样例文件
tests/sample-public-excerpt.html  随题样例：24 框完整公开片段（1237 字节）
tests/sample-proof.txt        随题样例：每框应逐字还原的校样（11 字节）
tests/verify_fragment.py      Python 独立核验（仅标准库，建议 -I 运行）
scripts/serve.sh              仅绑定 127.0.0.1 的静态服务
scripts/run-tests.sh          一键本地核验
scripts/run-headless.sh       本地浏览器无头测试（找不到浏览器则跳过）
```

## 运行与核验

```bash
# 方式一：静态服务 + 浏览器（沙箱环境若无执行位，用 bash 显式调用即可）
bash scripts/serve.sh
#   编辑页       http://127.0.0.1:8000/index.html
#   浏览器测试页 http://127.0.0.1:8000/tests/browser-tests.html

# 方式二：一键命令行核验（Node 测试 + 样例生成 + Python 独立核验 + 无头浏览器）
bash scripts/run-tests.sh

# 单独运行各层
node --test tests/serialization.test.mjs tests/verify-sample.test.mjs
node tests/generate-sample.mjs
python3 -I tests/verify_fragment.py \
  tests/sample-public-excerpt.html tests/sample-proof.txt
bash scripts/run-headless.sh

# 若脚本已具备执行位，也可直接 ./scripts/serve.sh
```

编辑页操作：点“载入获准公开校样”替换 24 框文字 → “下载公开片段”得到
`public-excerpt.html`，下载后可直接用浏览器打开；页面上的源码框实时显示
即将下载的 HTML，若残留任何内部底稿标记会红色告警。“重置为内部底稿”按钮
可把底稿装回编辑框，用于对照观察泄漏防护提示。

## 校样覆盖的边界（合成数据）

公开校样 `js/proof-data.js` 中的 `APPROVED_PROOF = "\n& <  😀\n"` 同时覆盖：

| 边界 | 校样中的位置 | 处理方式 |
| --- | --- | --- |
| 首行本来就是空行 | 首字符 `\n` | 源码额外补一个前导 `\n`，抵消解析器对首个换行的吞除 |
| 末尾换行 | 末字符 `\n` | 文本框内容原样保留 |
| 字面 `&` | 第 2 行 | 源码转义为 `&amp;`，`.value`/选中复制仍得到 `&` |
| 字面 `<` 与连续空格 | 第 2 行 `<  ` | `<` 转义为 `&lt;`；空格在 textarea 的 pre-wrap 语义下逐字保留 |
| emoji（4 字节 UTF-8） | 第 2 行 `😀` | 不转义、不替换，按 UTF-8 原样输出 |
| CRLF/CR 输入 | 测试构造 | 序列化前统一规范化为 LF，CRLF 校样与 LF 校样生成逐字节相同的片段 |

## 关键正确性要点

1. **旧底稿不进 HTML 源码**：导出只从每个 `textarea.value` 读取并重新构建
   标记，绝不 `outerHTML`/`innerHTML` 克隆编辑节点。浏览器测试专门复现
   “value 已改但 `defaultValue`/`outerHTML` 仍是底稿”的状态，并断言片段里
   不含任何底稿标记。
2. **首个换行补偿**：HTML 解析器会丢弃 `<textarea>` 起始标签后的第一个 LF；
   构建器检测到文本以 LF 开头时多写一个 LF，解析后逐字还原。
3. **可复制性**：公开片段使用 `readonly` 而不是 `disabled`，框内文字仍可
   框选；浏览器测试用 `setSelectionRange` 选中字面 `&` 并断言选区内容。
4. **体积**：24 框同校样的完整片段实测 1237 字节（UTF-8），上限 1274；
   Node 与 Python 两边各自独立测量断言。
5. **数据最小化**：片段无脚本、无内联事件、无注释、无外部 URL、无编辑态
   属性，仅含 doctype、charset 声明与 24 个只读框。

## 测试范围（真实正常与边界条件，无模拟绕过）

- Node 层（14 项）：换行规范化、转义顺序、首换行补偿、24 框完整往返、
  实体往返、注入惰性化、框间分隔、空文本/纯空格/连续空行、1274 字节上限、
  结构完整、数据最小化、CRLF 等价性、24 框与千框性能预算。
- Node 独立核验层（6 项）：不复用构建函数，以第二套手写解析器直接读取
  落盘样例，核验 UTF-8 合法性与体积、框数、底稿零残留、禁止内容、
  实体形态与逐字还原。
- 浏览器层（9 项）：真实解析器还原校样、只读框选择复制字面 `&`、
  `defaultValue` 旧底稿泄漏路径、体积、CRLF 等价、脚本注入惰性、性能、
  连续空格保留。
- Python 独立层：以独立实现重新解析片段并逐字比对校样，校验 UTF-8 合法性、
  体积、框数、底稿零残留与禁止内容（与 Node 独立核验同口径，供无 Node
  环境使用）。

## 边界与约束

- 所有输入均为工作区内合成数据；服务只监听 `127.0.0.1`，不联网安装、
  不访问外部目标、不读取凭据、不上传任何内容。
- 不包含、也不测试任何漏洞利用、过滤绕过、入侵或规避行为；“注入”测试仅
  验证转义输出在解析后保持惰性文本与逐字保真。
