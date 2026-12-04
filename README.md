# 表达式语言脱敏器（Desensitizer）

把一个自包含小型表达式语言中的**受限定义名**与**受限字符串字面量**替换为
占位符，同时完整保留原始语法结构、词法绑定与遮蔽关系。生成文本会被重新解析
并逐项核验，且输出中不允许带出任何原密值。纯标准库实现，无第三方依赖。

## 1. 表达式语言

```
expr     := add
add      := postfix ('+' postfix)*            # 加法，左结合
postfix  := atom ('(' add ')')*               # 单参数函数调用，可链式（柯里化）
atom     := NUMBER | STRING | IDENT
          | 'let' IDENT '=' add 'in' add      # 嵌套作用域定义
          | 'fun' IDENT '->' add              # 单参数函数
          | '(' add ')'
```

- `NUMBER`：`[0-9]+`
- `STRING`：双引号字符串，支持转义 `\"`、`\\`、`\n`、`\t`、`\r`，
  AST 中保留**反转义后的原始内容**
- `IDENT`：`[A-Za-z_][A-Za-z0-9_]*`；关键字 `let` / `in` / `fun`
- 注释：`;` 到行尾
- `let` 的右值在新作用域**之外**求值（不能引用正在定义的名字）；函数体在
  参数作用域内求值；内层同名定义遮蔽外层定义。

## 2. 脱敏规则

### 受限名称（`restricted_names`）

1. 每个受限名称的**所有定义点**（`let` 与函数参数）与所有引用都被替换。
2. 同一定义的全部引用得到**同一个占位符**；同一名称的不同定义（互相遮蔽、
   永不同时可见）也归为同一个等价类，使用同一占位符——遮蔽结构原样保留。
3. 两个**互不同时可见**的受限名称可以共用占位符；同时可见的名称必须不同。
   据此构建名称级**干涉图**（节点 = 受限名称，边 = 某处作用域重叠），
   所需不同占位符的最少数 = 干涉图的**色数**，由 DSATUR 分支定界精确求解
   （另附 `brute_force_chromatic` 穷举实现，测试中对随机小图交叉核验）。
4. 占位符标识符从 `PLACEHOLDER`、`PLACEHOLDER_2`、… 中选取，生成前扫描源码
   全部标识符避让，因此公开标识本身叫 `PLACEHOLDER` 也不会被捕获或改名。
5. 非受限（公开）定义与自由变量保持原名；受限名称若只以自由变量形式出现
   （没有封闭定义）直接报错 `DesensitizeError`。

### 受限字面量（`restricted_literals`）

1. 反转义内容等于受限值的字符串字面量替换为带引号的占位符
   `"SECRET_LITERAL"`、`"SECRET_LITERAL_2"`、…；同一密文多处出现共用一个，
   不同密文分别分配（同样避让源码已有标识符，包括空字符串密文）。
2. 泄漏检查在 **token 层面**进行：名称按标识符 token 比对，字面量按字符串
   token 的原始内容精确比对，避免“密文恰为公开字符串子串”的误报，同时
   保证与密文完全相等的字面量不可能残留。

## 3. 公开 API

```python
from desensitizer import desensitize, verify_output

result = desensitize(
    source,
    restricted_names=["token"],          # 受限定义名（可省略/为空）
    restricted_literals=["s3cr3t"],      # 受限字符串字面量（可省略/为空）
)
result.text                       # 脱敏后、可重新解析的文本
result.name_placeholders          # {"token": "PLACEHOLDER"}
result.literal_placeholders       # {"s3cr3t": "SECRET_LITERAL"}
result.min_name_placeholders      # 名称干涉图色数（最少名称占位符数）
result.min_total_placeholders     # 名称占位符数 + 不同密文数
result.interference_edges         # 名称级干涉边
result.coloring                   # 受限名称 -> 颜色编号
result.binding_placeholders       # 绑定 id -> 占位符
result.free_variables             # 自由变量名
result.verify_report              # 重解析核验报告
```

`verify_output(source, sanitized, restricted_names=..., restricted_literals=...)`
对外提供独立核验（例如检查被外部存储或篡改过的输出），任何不符抛出
`DesensitizeError`。

辅助入口：`parse(source)`、`resolve(tree)`、`tokenize(source)`、
`chromatic_number(nodes, edges)`、`brute_force_chromatic(nodes, edges)`。

### 核验内容（每次 `desensitize` 内部都会执行）

1. 生成文本重新词法分析、解析、作用域解析；
2. 树结构（节点类型与子节点顺序/数量）逐路径一致；
3. 定义点按结构路径一一对应，每个变量引用仍绑定原来的定义；
4. 遮蔽对集合完全一致；
5. 同名受限定义的占位符在所有定义点一致；公开定义与公开引用标识符不变；
6. 输出标识符中无任何受限名称，输出字符串字面量中无任何受限密文；
7. 数字、未受限字符串（含转义）原样往返。

## 4. 运行方法

需要 Python 3.11（在 3.11.6 上验证），无需安装任何依赖。

```bash
# 题目指定的测试入口
python3 -m unittest discover -s tests -v

# 隔离模式（忽略 cwd/用户 site-packages，防目录投毒）
python3 -I run_isolated_tests.py

# 手工场景演示（正常、遮蔽、干涉、占位符碰撞、转义引号、柯里化交错）
python3 demo.py
```

## 5. 验证范围（本地合成数据，无联网/无真实密值）

共 60 个单元测试，分五组：

| 测试文件 | 覆盖内容 |
| --- | --- |
| `tests/test_lexer.py` | 关键字/符号、转义引号与反斜杠的原始内容保留、注释、未闭合字符串、非法转义、非法字符定位 |
| `tests/test_parser.py` | 加法左结合、括号、嵌套 let/fun、括号表达式调用、链式调用、尾随 token 与缺失关键字报错 |
| `tests/test_resolver.py` | let/参数绑定、自由变量、遮蔽对、RHS 在新作用域外解析、共存边、同名遮蔽不产生干涉边、三层嵌套团 |
| `tests/test_coloring.py` | 空图/单点/无边图/三角团/钻石图/4 团+孤立点；40 个固定随机种子小图与穷举色数逐一核对 |
| `tests/test_desensitize.py` | 端到端：一致占位符、公开名保留、重解析绑定分区一致、不相交作用域共用占位符、团/钻石/链式场景的最少数、遮蔽（含跨分支同名）、公开标识叫占位名/字面量占位名碰撞、转义引号密文清除、同密文共用与异密文分离、空字符串密文、密文为公开字符串子串、无密文残留、受限自由变量报错、篡改输出被拒、重复输入报错、未使用限制项上报、公私混合交错程序 |

最少性证据：名称占位符数来自干涉图的精确色数（DSATUR 分支定界），
且 `test_coloring.py` 用独立穷举实现对随机小图做了交叉核验；端到端测试对
不相交作用域（1）、钻石（2）、三角团（3）、四层共存（4）等形状断言了具体
占位符数量与共用关系。所有断言均基于实际执行输出，未使用真实凭据，
全部数据为本地合成。

## 6. 模块布局

```
desensitizer/
  ast.py            # AST 节点、绑定/引用记录、树遍历
  lexer.py          # 词法分析（字符串转义在此还原）
  parser.py         # 递归下降解析
  resolver.py       # 作用域栈、绑定 id、共存边、遮蔽对
  coloring.py       # 精确色数（DSATUR）+ 穷举交叉核验
  printer.py        # 带括号的结构化打印与字符串重新转义
  desensitizer.py   # 公开 API、占位符命名、重解析与泄漏核验
tests/              # 五组共 59 个 unittest 用例
demo.py             # 手工场景演示
run_isolated_tests.py  # python3 -I 测试入口
```
