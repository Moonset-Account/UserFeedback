# rowmap — 行位置映射库

`rowmap` 是向量执行器的位置映射库。过滤（filter）、展开（unnest/explode）
和外连接（outer join）都会改写行号；连续组合（Compose）后，再把结果散回
（scatter）最初的物理行。

## 公开 API

### 构造

| 成员 | 说明 |
| --- | --- |
| `IdentityRun(src, length)` | 连续段：`length` 个位置，第 k 个取源行 `src+k`。 |
| `IndirectRun(srcs)` | 间接索引段：复制 `srcs`，允许重复索引。 |
| `PaddingRun(length)` | 补空行段：`length` 个位置，没有物理行。 |
| `New(chunks ...Chunk)` | 校验并复制各段，合并相邻且语义等价的段。0 长度段被忽略。 |
| `Chunk{Kind, Len, Src, Indices}` | 低层段结构；`ChunkIdentity`/`ChunkIndirect`/`ChunkPadding`。 |

`New` 会校验：未知段类型、间接段长度与索引数不符、恒等段源越界（uint64
溢出）、总长度溢出。错误均可用 `errors.Is` 匹配（`ErrInvalidChunk`、
`ErrIndirectLength`、`ErrLengthOverflow`）。

### 读取

| 成员 | 说明 |
| --- | --- |
| `(*Mapping).Len()` | 结果位置总数。 |
| `(*Mapping).NumChunks()` | 当前压缩段数。 |
| `(*Mapping).Chunks()` | 段的深拷贝。 |
| `(*Mapping).At(pos)` | 全局位置 `pos` 的 `Entry`。 |
| `(*Mapping).Read(start, count)` | 全局窗口 `[start, start+count)` 的 `Entry` 切片。 |

`Entry` 含 `Pos`（全局结果位置）、`Src`（物理行）、`Padding`（是否为补空
行）。窗口使用**全局位置**，不随切片重置；读取只展开与窗口相交的段，因此
十亿行恒等映射读几十项仍为 O(count + log 段数)。

### 组合

| 成员 | 说明 |
| --- | --- |
| `(*Mapping).Compose(next)` | `result[i] = next[a[i]]`。任一端的补空保持为补空，补空位置不会去索引 `next`。 |
| `ComposeAll(maps...)` | 按 `maps[0]` 先应用的顺序链式组合：`last[...first[i]...]`。 |

组合保持压缩：恒等段对恒等段仍是一个段；间接段逐项解析后按连续运行重分组，
并会合并相邻补空段。源位置越界返回 `ErrComposeSource`；空列表返回
`ErrNoMappings`；`nil` 映射返回 `ErrNilMapping`。

### 散回物理行

| 成员 | 说明 |
| --- | --- |
| `ScatterWindow(m, start, count, values)` | 把窗口内每个结果位置的 `values[k]` 散回物理行。 |
| `ScatterUpdates(m, []Update)` | 按显式全局位置更新后散回；允许乱序，重复位置返回 `ErrDuplicateUpdate`。 |
| `Merge(results...)` | 合并分别执行的多个切片结果，仍按全局位置裁决。 |

返回值 `ScatterResult[T]`：

- `Writes []ScatterWrite[T]` — 每个物理行最终写入的值，`Pos` 为获胜的
  **全局结果位置**；按 `Src` 升序。
- `Conflicts []Conflict` — 发生写冲突的行：`Src`、`Positions`（所有实际结果
  位置，升序）、`Winner`（最后一个实际结果位置）。按 `Src` 升序。
- `Dropped []uint64` — 落到补空行的全局位置，没有物理行可写，升序。

裁决规则：

1. **补空行不占原列位置**：补空位置不产生写入，只记入 `Dropped`，且不参与
   冲突判定。
2. **同一行多个结果时按最后一个实际结果位置裁决**：比较的是全局结果位置，
   与遍历顺序无关；实现按位置显式比较，因此乱序输入也一致。
3. **切片执行沿用全局位置**：单独散回一个切片时，各 `Writes.Pos`/`Winner`
   仍是全局位置；`Merge` 让并行切片的结果与整窗散回完全一致，并汇总跨切片
   的冲突位置列表。

## 运行方法

```sh
go test ./...                      # 全部测试
go test -run . -count=1 -v ./...   # 详细、禁用缓存
go test -race -count=1 ./...       # 竞态检测（已实测通过）
```

Go 1.20.2，模块仅依赖标准库。

## 验证范围（本地合成数据）

`go test ./...` 全部通过（见实际运行输出）。覆盖：

- **正常场景**：构造/复制、压缩段合并、全局窗口读取（含跨段边界、空窗口、
  窗口末尾对齐）、`At`、`Chunks` 深拷贝隔离。
- **边界**：段类型非法、间接段长度不符、恒等段 uint64 溢出、总长度溢出、
  越界窗口、`nil` 映射、散回 `values` 长度不符、重复更新位置、空结果。
- **十亿行恒等映射**：单段存储不展开，读末尾 50 项只展开所需段；恒等段组合
  恒等段仍为单段，读窗口位置正确。
- **交错多层管道**：过滤 →（展开 + 重复）→ 左外连接（真实行与补空行交错）
  三层 `ComposeAll`，逐项手工核对最终物理行。
- **补空在间接段内**：间接索引指向 `next` 的补空段时转为补空并合并相邻补空段。
- **写冲突与补空**：重叠/重复索引的窗口散回、`Dropped` 记录、最后一个实际
  位置获胜、补空不参与裁决、`ScatterUpdates` 乱序与重复拒绝。
- **全局切片语义**：单切片散回不虚构窗口外冲突；`Merge` 多切片结果与整窗
  散回逐项一致，并汇总跨切片冲突位置。
- **随机模型对照**（`rowmap_ref_test.go`，各 300 轮）：随机段布局的窗口读取、
  随机 `Compose`（含自动补齐 `next` 长度）、随机 `ScatterWindow` 与
  切片 + `Merge`，全部与朴素逐项模型比对写入值、获胜位置、冲突位置列表与
  `Dropped`。

未包含：基准测试与大整数下标以外的性能断言；未做联网、外部数据或依赖安装。
