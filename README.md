# cliphist — 按字符区间追踪来源的剪贴历史库

`cliphist` 是一个纯本地、无外部依赖的 Go 库（Go 1.20.2），为共享桌面的剪贴
历史提供**字符级来源（provenance）追踪**与**来源撤回（revocation）**能力。
所有偏移量均按 Unicode 码点（rune）计数，屏蔽按字符一对一替换，不改变文本长度。

## 设计模型

- **来源 `SourceID`**：每次 `Copy` 为整条内容分配一个全新来源；重复粘贴同一
  文本得到两个相互独立的来源，可分别撤回。人工核准的替换串、用户键入的文本
  也各自获得独立来源。
- **条目 `EntryID` 与 `Span`**：每个条目由文本和若干 `Span{Start,End,Sources}`
  组成，半开区间 `[Start, End)` 内每个字符都携带一组来源（取并集）。
- **转换（`Transform`）**：生成**新条目**，不改动输入条目。两种精度：
  - 显式区间映射：`RangeMap` 给出输入区间 → 输出区间的对应；输出位置至少被
    一个映射覆盖，重叠映射合法且来源取并集。
  - 整块转换（`WholeBlock: true`）：只声明整块关系时**保守地**把全部输入的
    全部来源附加到整块输出的每个字符。
- **核准替换串**：获得独立来源。`Replace` 使用“继承模式”（`ApprovedInherit`），
  替换处同时保留被替换区间的来源与新独立来源；普通 `Transform` 的核准区间
  可以只携带独立来源。
- **撤回是全局且只增的集合**：`Revoke` 不修改任何已存版本，屏蔽在渲染时根据
  全局撤回集合实时计算。因此：
  - 打开旧条目/旧快照时，只有**仍带**被撤回来源的字符被屏蔽（`Render` /
    `RenderSnapshot`）；
  - 撤回之后再从旧条目派生，新版本继承同样的来源，屏蔽自动延续（含整条派生
    链与整块转换）；
  - `Edit` 把旧版本压入条目内的撤销栈，`Undo` 只恢复文本与来源版本，触碰不
    到全局撤回集合——**撤销一次用户编辑不可能让已撤回文字恢复可读**。
- 并发安全：`Library` 内部用 `sync.RWMutex` 保护；对外返回的 `Entry` 是深拷贝
  快照，调用方篡改不影响库内状态。

## 公开 API

| 符号 | 说明 |
| --- | --- |
| `New() *Library` | 创建空库 |
| `Copy(text string) (EntryID, SourceID)` | 记录剪贴内容，返回条目 ID 与独立来源 |
| `Entry(id) (Entry, error)` | 取条目当前版本快照 |
| `List() []Entry` | 按 ID 序列出全部条目 |
| `Transform(TransformSpec) (TransformResult, error)` | 通用转换：显式映射或整块保守映射，支持核准区间 |
| `Concat([]ConcatPart) (TransformResult, error)` | 拼接整条目，自动生成区间映射 |
| `Extract(id, Interval) (TransformResult, error)` | 摘取字符区间派生新条目 |
| `Replace(id, Interval, replacement) (TransformResult, error)` | 核准替换（继承+独立来源）；空串为删除 |
| `Edit(id, Interval, newText) (Entry, SourceID, error)` | 条目内用户编辑（可撤销），键入文本取得独立来源 |
| `Undo(id) (Entry, error)` | 撤销最近一次用户编辑 |
| `CanUndo(id) bool` | 是否存在可撤销编辑 |
| `Revoke(SourceID)` / `IsRevoked(SourceID) bool` | 全局撤回 / 查询 |
| `Render(id) (string, error)` | 按当前撤回集合渲染屏蔽文本 |
| `RenderSnapshot(Entry) string` | 用当前撤回集合渲染历史快照 |
| `TextLen(id) (int, error)` | 文本 rune 长度 |
| 类型 | `SourceID`、`EntryID`、`Interval`、`Span`、`Entry`、`RangeMap`、`TransformSpec`、`ApprovedSource`、`TransformResult`、`MaskRune` |
| 哨兵错误 | `ErrEmptyText`、`ErrEntryNotFound`、`ErrDuplicateInput`、`ErrInvalidInterval`、`ErrOutputNotCovered`、`ErrApprovedOverlap`、`ErrApprovedRangeInvalid`、`ErrNothingToUndo`（配合 `errors.Is` 使用） |

## 运行方法

```bash
go test ./...            # 全部本地离线测试
go test -race ./...      # 竞态检测
go test -cover ./...     # 语句覆盖率（本地实测 93.9%）
go test ./... -v         # 查看逐用例结果
```

模块名 `cliphist`，无第三方依赖，不需要联网或安装任何包。

## 验证范围（全部使用合成输入，本地离线）

`cliphist_test.go` 与 `edge_test.go` 中的断言覆盖：

1. **正常场景**：复制/渲染、显式区间映射转换、拼接、摘取、替换、整块转换。
2. **重复粘贴**：同文本两次 `Copy` 来源独立；拼接后分别撤回，两份来源都能
   被屏蔽，原始条目同步屏蔽。
3. **整块保守策略**：只声明整块关系时，任一输入来源被撤回则整块输出全部屏蔽。
4. **核准替换串独立来源**：独立来源可单独撤回；继承模式下旧来源撤回同样屏蔽
   替换处；非继承核准区间在输入来源全部撤回后仍可读。
5. **撤回后打开旧条目**：`RenderSnapshot` 只屏蔽仍带该来源的部分；派生条目
   中已不携带该来源的字符保持可读。
6. **派生继承撤回**：撤回先于派生时，摘取、多级派生链、整块派生均保持屏蔽。
7. **撤销不恢复已撤回文字**：撤回先于/后于编辑两种交错顺序，`Undo` 后原始
   字符仍被屏蔽；多次编辑逐级撤销行为正确；用户键入的独立来源不受牵连。
8. **交错场景**：撤回—跨边界编辑—再撤回—撤销的混合序列。
9. **边界**：空文本复制、纯插入/纯删除、替换长度伸缩、末尾区间替换、CJK
   多字节文本的 rune 偏移与等长屏蔽、快照深拷贝防篡改。
10. **输入校验**：未知条目、重复输入、非法区间、输出未覆盖、核准区间越界/
    重叠、整块模式附带映射、无条目可撤销等，均返回可 `errors.Is` 识别的错误。

## 范围说明

- 本库只实现题面规定的**防御性**来源追踪与屏蔽判断，不含任何利用、入侵或
  规避逻辑；测试均为普通功能测试，不接触真实账户、设备或外部系统。
- 屏蔽采用固定 `MaskRune` 一对一替换；未实现加密存储、持久化或网络同步，
  这些不在题面要求内。
