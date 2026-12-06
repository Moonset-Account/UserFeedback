# fixed-width-expr-optimizer

面向 **带符号 / 无符号 8、16、32 位整数表达式树** 的常量折叠与化简模块（Node.js ≥ 24，纯 ESM，零第三方依赖、全程离线）。

优化器在把新树交给执行器时，严格保留三类可观察行为：

1. **返回位串**：固定宽度的 `0/1` 字符串（MSB 在前），宽度与内容逐位一致；
2. **第一次可观察错误**：稳定错误码（`DIV_BY_ZERO` / `OVERFLOW` / `INPUT_MISSING` / `INPUT_INVALID`）及时序；
3. **实际读取的输入次序**：每次输入节点被成功求值都按序记录名字，短路与重写都不会多读、少读或乱序。

题面特别要求的场景已被显式处理并测试：**即使条件的两个分支都折叠成同一个常量，条件表达式中原本会执行的输入读取也会保留**——优化树会改写成 `seq(条件, 共享常量/分支)`，而不是裸常量。

## 运行方法

```bash
# 运行全部测试（题面指定命令）
node --test tests/*.test.mjs

# 或
npm test

# 查看题面重点场景的离线演示
node scripts/headline-demo.mjs
```

仅使用 Node 内置能力与本地合成数据；不安装依赖、不联网、不接触真实账户或外部系统。

## 表达式树 IR

所有节点都是普通 JSON 可序列化对象（内部不使用 BigInt 存储），根路径约定为 `root`，子路径如 `root.args[0]`、`root.test`。

| 节点 | 形状 | 说明 |
| --- | --- | --- |
| 常量 | `{ kind:'lit', width, signed, bits }` | `bits` 是长度恰为 `width` 的位串；`width` 可取 1/8/16/32 |
| 输入 | `{ kind:'input', name, width:8\|16\|32, signed }` | 执行时从输入映射取值并记录读取次序 |
| 运算 | `{ kind:'op', op, width, signed, trunc, overflow, args }` | 见下 |
| 条件 | `{ kind:'ite', test, then, else }` | 短路：只求值条件与被选分支 |
| 短路逻辑 | `{ kind:'logic', op:'and'\|'or', left, right }` | 结果为 1 位布尔 |
| 顺序 | `{ kind:'seq', steps:[...], body }` | 依次求值 `steps`（丢弃值，错误照常传播），再求 `body` |
| 位宽转换 | `{ kind:'convert', width, signed, value }` | 与运算对操作数的强制转换同语义（零扩展 / 保留低 width 位） |
| 错误 | `{ kind:'error', code, message, ... }` | 折叠出的“必然报错”节点，被求值时抛出对应错误 |

`op` 名称：

- 算术：`add sub mul div mod neg`
- 位运算：`band bor bxor bnot shl shr`（`shr` 在 `signed:true` 时为算术右移，否则逻辑右移）
- 比较：`eq ne lt le gt ge`（按节点 `signed` 域解释，结果为 `width:1` 位串）

每个 `op` 节点**显式携带**：

- `width`：运算位宽 `8 | 16 | 32`（也接受别名 `w`）；
- `signed`：`true` 有符号二补码 / `false` 无符号（也接受 `sign:'signed'|'unsigned'`、`signedness` 别名）；
- `trunc`：结果截断方式，规范值 `'low'`（取低 width 位，二补码落位；`wrap/mod/mod2/truncate` 为别名）；
- `overflow`：越界行为 `'wrap'`（默认回绕）、`'error'`（抛 `OVERFLOW`）、`'saturate'`（钳到该符号域极值；别名 `throw/clamp`）。

混合位宽规则：运算先把每个操作数位模式按 `coerceBits` 转换到节点 `width`——源宽较小高位补 0，源宽较大保留最低位；不做符号扩展。

除法语义：`div` 为向零截断（BigInt 语义），`mod` 余数随被除数符号；除数为 0 抛 `DIV_BY_ZERO`。经典边界 `INT8_MIN / -1` 在 `overflow:'wrap'` 下回绕为 `10000000`，在 `'error'` 下报 `OVERFLOW`，在 `'saturate'` 下得 `127`。

输入值支持 `number | bigint | '0x..' | '0b..' | 十进制字符串 | { bits }`，按节点宽度落位；输入源可以是普通对象、`Map` 或 `(name) => value` 函数。

## 公开 API

```js
import {
  // 构造器
  lit, litBits, boolLit, inputNode, op, arith, ite, logic, seq, convertNode, errorNode,
  // 执行
  execute, evaluate,
  // 优化
  optimize,
  // 对照
  compareTrees, differentialSweep, verifyOptimization,
  // 校验 / 工具 / 错误
  validateTree, sameStructure, enumeratePaths,
  ExprError, TreeError, ErrorCode,
  bitsFromInt, valueToBits, coerceBits,
} from './src/index.js';
```

### `execute(tree, inputs)` → 结果对象（不抛表达式级错误）

成功：

```js
{ ok:true, width:8, bits:'00000001', signed:false, hex:'0x1',
  unsigned:1, signedValue:1, reads:[{ name:'a', path:'root.test.args[0]' }] }
```

失败（第一个可观察错误）：

```js
{ ok:false, error:{ code:'DIV_BY_ZERO', message, path:'root.args[1]', op:'div', details:{...} },
  reads:[{ name:'a', path:'...' }] }
```

`evaluate(tree, inputs)` 同语义，但失败时抛 `ExprError`（带 `code/path/op/details`）。

### `optimize(tree)` → `{ tree, report }`

`tree` 是可直接交给 `execute` 的新树；被折叠的常量节点带 `origin` 注解。`report` 为纯数据：

```js
{
  schema: 'fixed-width-expr-optimizer/report@1',
  entries: [
    { id:'t001', action:'fold'|'fold-error'|'rewrite'|'shortcut'|'preserve-equal-branches'|'preserve-effect',
      path:'root', kind:'op', op:'add', detail:'...',
      value:{ width:8, bits:'...', hex:'...' },        // fold 成功时
      error:{ code:'DIV_BY_ZERO', message:'...' },      // fold-error 时
      originPaths:['root','root.args[0]', ...],        // 被折叠子树的全部原位置
      replacement:'lit'|'error'|'seq'|... }
  ],
  folded: [ /* action 为 fold/fold-error 的条目 */ ],
  stats: { nodesBefore, nodesAfter, transforms, folds, foldErrors },
}
```

优化手段：自底向上常量折叠（纯常量子树用执行器空输入求值，错误折叠为 `error` 节点）；代数化简（`x+0`、`x*1`、`x|0`、`x&全1`、`x^0`、`shl/shr(x,0)`、`sub(0,x)→neg(x)`、`bxor(x,全1)→bnot(x)`、双层 `bnot/neg` 消去、`eq(x,x)→1` 等）；常量条件/短路的安全选择；**同结构分支（含同常量）改写为 `seq(条件, 共享分支)`**；会丢弃含读取/错误操作数的改写一律用 `seq` 保留求值；宽度不一致时插入 `convert` 保证返回位串宽度不变。

### `compareTrees(original, optimized, inputs)` → 对照结果

```js
{ match:true, bitsEqual:true, errorEqual:true, readsEqual:true, statusEqual:true,
  original:{ status:'ok', ... }, optimized:{ status:'ok', ... }, differences:[] }
```

逐项比较 `bits`（含宽度）、错误 `code`、`reads` 的名字序列；任一不符 `match:false` 并在 `differences` 给出字段与双方值。第二参数也接受 `optimize()` 的 `{ tree, report }` 返回值。

### `differentialSweep(original, optimized, cases)` / `verifyOptimization(original, cases)`

`cases` 为输入映射数组，或 `{ name, inputs }` 数组；返回 `{ total, matched, mismatched, mismatches, results }`。`verifyOptimization` 会先优化再批量对照，出现不一致时抛出带首个差异与 `tree/report` 的错误。

## 验证范围与实测证据

测试位于 `tests/`（`support.mjs` 是确定性随机生成器，不匹配 `*.test.mjs`，不会被当作测试文件）：

- `tests/bit.test.mjs`：位串/二补码/宽度转换/输入归一化边界；
- `tests/evaluator.test.mjs`：8/16/32 位有符号/无符号回绕、`overflow` 三策略、除零与 `INT_MIN/-1`、移位/比较、读取次序、短路、`seq`、错误节点与非法树；
- `tests/optimize.test.mjs`：折叠与原位置登记、错误折叠、恒等/消去规则的读取保留、宽度保持、短路选择、JSON 纯净性与原树不变；
- `tests/preservation.test.mjs`：题面核心（同常量分支保留条件读取，结构+行为双断言）、多读取次序、不同表达式折成同常量、同构分支、嵌套交错、“先读取后报错”、同错误分支、对照器敏感性；
- `tests/differential.test.mjs`：3 个固定种子共 72 棵随机合成树（混合位宽/策略/短路/seq/同分支重点形状）× 每棵 20 组边界+随机输入 = **1440 次同输入对照，全部一致**；另有 12 棵固定回归树 × 30 用例；
- `tests/reference.test.mjs`：独立写法的参考预言机覆盖 3 位宽 × 2 符号 × 3 溢出策略 × 6 算术运算 × 边界/随机操作数，共 **12852 个算术用例全部一致**；
- `tests/api.test.mjs`：公开导出、README 与 `package.json` 契约。

开发过程中对照测试曾实际捕获两处缺陷并已修复：双层 `bnot/neg` 规则最初只消去一层（差分断言发现位串不符，已改为返回宽度归一化后的最内层操作数）；对照器最初在双方都报错时误报 `bits` 差异（已改为双方均错误时只比错误码与读取次序）。

**最终复核（本机 Node `v24.15.0`，命令 `node --test tests/*.test.mjs`）**：`tests/` 下 7 个 `*.test.mjs` 文件共 **44 个测试全部通过（pass 44 / fail 0）**，原始输出保存在 `test-run.log`；其中包含上述 1440 次随机差分对照与 12852 个独立预言机用例的实测汇总行。`node scripts/headline-demo.mjs` 对 `a ∈ {-128,-1,0,1,127}` 均输出 `match=true` 且读取序列为 `[a]`。所有验证均使用固定种子的本地合成数据，未访问网络或外部系统。

## 目录

```
src/bit.js         位串与 BigInt 转换
src/errors.js      ExprError / TreeError / 错误码
src/ir.js          IR 构造器、策略规范化、校验、路径与结构相等
src/evaluator.js   执行器（读取 trace、短路、策略化算术）
src/optimize.js    常量折叠与化简 + 位置报告
src/compare.js     双树对照与批量差分
src/index.js       公开 API 桶文件
tests/*.test.mjs   上述测试
scripts/headline-demo.mjs  题面场景演示
```

## 安全与合规说明

本模块只处理本地合成的整数表达式与输入映射，不包含任何网络、凭据、进程执行或真实目标访问；测试数据全部由固定种子生成或手工边界值构成。实现中的错误处理仅为题意要求的防御性语义（除零、溢出、缺失/非法输入、非法树），不涉及攻击、利用或规避载荷。
