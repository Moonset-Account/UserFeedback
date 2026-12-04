# 按产物指纹驱动的增量构建器

一个零依赖、纯 ESM 的增量构建内核。输入一张**动作依赖图**和一个**可注入的
执行函数**，构建器按拓扑序执行动作，并以**单个产物的内容指纹**（默认
SHA-256）作为增量判定的唯一依据。

典型场景：一个动作同时生成接口文件、调试符号和打包描述三份产物，三个下游
动作各自只消费其中一份。上游因输入改动必须重跑，但只有指纹真正变化的那
份产物才会让对应的消费者重跑。

## 运行环境与命令

- 目标运行时：**Node.js 24.15.0**（`node:test` 内置测试运行器）。
- 正式验收命令（题面要求）：

  ```bash
  node --test tests/*.test.mjs
  ```

  或 `npm test`。

- 本仓库开发环境的默认 `node` 为 v16，无法运行 `node --test`。为在该环境
  下取得实测证据，附带两套等价验证（断言同样基于 `node:assert/strict`）：

  ```bash
  node scripts/smoke.mjs                                   # 9 个关键场景
  node --experimental-loader \
    scripts/node-test-shim-loader.mjs \
    scripts/run-tests-v16-shim.mjs                         # 同一份 tests/ 全量 20 用例
  ```

  shim 仅把 `node:test` 的 `test/describe/beforeEach` 重定向到最小本地实现，
  被测代码与断言一行不改。

- 端到端示例：`node examples/basic.mjs`

## 公开 API

### `new IncrementalBuilder(options)`

| 选项 | 类型 | 说明 |
| --- | --- | --- |
| `graph` | `object` | 动作依赖图，`{ actions: Action[] }` |
| `execute` | `(action, ctx) => outputs \| Promise<outputs>` | **必需**，注入的执行函数 |
| `sourceProvider` | `(sourceName) => string \| Uint8Array \| null` | 外部源内容提供者，返回 `null/undefined` 表示源缺失 |
| `initialState` | `object` | 由 `serialize()` 得到的历史状态，用于跨进程恢复 |
| `hasher` | `(content) => string` | 自定义指纹函数，默认 SHA-256（`sha256:<hex>`） |

**动作定义 `Action`：**

```js
{
  name: 'gen',
  inputs: [
    { kind: 'source', from: 'src/main.ts', as: 'code', required: true },
    { kind: 'action', from: 'gen', output: 'interface', as: 'iface', required: true },
  ],
  outputs: [
    { name: 'interface', required: true },   // 必需输出缺失 => 动作失败
    { name: 'debug', required: false },      // 可选输出可消失，向下游传播 missing
  ],
}
```

- 输入边精确到上游的**单个命名产物**（`from` + `output`）。
- `required` 默认为 `true`；输出简写字符串 `'debug'` 表示必需输出。
- `as` 是执行上下文中的键名，缺省为 `from.output` 或源名。

**执行上下文 `ctx`：**

- `ctx.inputs`：`{ [as]: 内容 }`，缺失的可选输入为 `null`。
- `ctx.input(key)`：按键取内容，缺失返回 `null`。
- 执行函数返回 `{ 输出名: string|Uint8Array }`；可选输出直接缺键或给
  `null/undefined` 即表示本次未产出。抛错、返回未声明产物、缺少必需产物
  都判定为动作失败。

### `await builder.build(options?)`

`options.execute` 可仅对本次构建覆盖默认执行函数。返回报告：

```js
{
  ok: boolean,
  ran: string[],          // 本次实际执行的动作（拓扑序）
  skipped: string[],      // 输入指纹未变、命中缓存的动作
  stopped: [{ action, reason }], // 必需输入缺失而停止的动作（含整个下游分支）
  failed: [{ action, error }],   // 执行抛错/输出非法的动作
  changes: { [action]: { added: [], modified: [], removed: [] } }, // 逐产物差异
  outputs: { [action]: { [out]: { fingerprint } | { missing: true } } },
}
```

### 其他方法

- `builder.serialize()` / 构造参数 `initialState`：状态 JSON 化往返，
  支持 Buffer（以 base64 编码），可跨进程持久化。
- `builder.isPending(actionName)`：动作是否因上次失败而等待强制重跑。
- `builder.getInputSnapshot(actionName)`：上次成功（或 pending 时记录）的
  输入快照，用于审计。
- 导出的 `fingerprint(content)`：默认 SHA-256 指纹函数，可直接用于断言。

## 增量语义（题面要求的落实）

1. **上游因输入改动必须重跑**：任一源输入或上游产物输入的指纹/缺失状态
   与上次成功快照不同，动作即标记 dirty。
2. **逐项比较输出内容**：动作重跑后，对每个命名产物单独比对指纹，报告
   `added/modified/removed`；只有消费了变化产物的下游才重跑，其余跳过。
3. **可选输出消失传播为缺失**：成功动作本次未产出某个可选产物时，下游
   可选输入以 `null` 重跑；下游若把该输入声明为必需，则该下游停止。
4. **必需输入消失时分支停止**：动作进入 `stopped`，不执行、不写状态，
   其整个下游传递停止；同一张图里的独立分支照常构建。
5. **只有整次成功的动作能更新指纹集**：执行抛错、返回未声明产物或缺
   必需产物时，本次所有产物（含已"写出"的部分产物）一律丢弃，动作标记
   `pending`，下次构建强制重跑；历史成功指纹保留但不参与本次视图，下游
   看到的是全缺失，半成品不会泄漏。
6. **失败修复后与干净构建一致**：修复后的最终产物指纹集与从零干净构建
   逐动作相等；与故障无图依赖的动作调用次数完全相同，必需分支在失败轮
   停止、修复轮补跑，可选分支按缺失传播规则各计一次重跑。

## 验证范围

`tests/builder.test.mjs` 共 20 个用例，全部使用本地合成数据，无网络与
外部依赖：

- 正常路径：全量首建、无变化全跳过、源变化但产物指纹不变、逐产物精确
  重跑（仅 interface 变化时 debug/manifest 分支不重跑）。
- 边界：可选输出消失/恢复、必需源消失的分支停止与恢复（同内容恢复命中
  缓存、新内容恢复触发重跑）、必需产物缺失、未声明产物、未提供
  `sourceProvider` 时源按缺失处理、Buffer 指纹与持久化往返。
- 交错：菱形依赖单支路改动、独立源各自独立重跑、同一轮失败与成功并存
  时独立分支不受波及、失败动作的部分产物不泄漏、修复后与干净构建的
  指纹集及调用次数核对。
- 图校验：依赖环、不存在的上游、未声明产物引用、动作名重复、未注入
  `execute`。

## 目录结构

```
lib/builder.mjs                  构建内核（唯一生产代码）
tests/builder.test.mjs           node:test 正式测试（20 用例）
examples/basic.mjs               端到端使用示例
scripts/smoke.mjs                Node 16 可跑的关键场景冒烟
scripts/node-test-shim*.mjs      Node 16 下运行同一份 tests/ 的最小 shim
package.json
```
