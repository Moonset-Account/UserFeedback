# 三列整数键分区精确裁剪器

按三列整数键的字典序对分区表切段，在不枚举键的前提下，依据三值逻辑
（TRUE / FALSE / UNKNOWN）布尔谓词精确裁剪分区，并为每个保留分区返回
字典序最小的见证键。

## 语义约定

- **存储序**：三列键 `(col0, col1, col2)` 按字典序排列，每列 **NULL 排在
  所有整数之前**。
- **分区**：半开区间 `[Lo, Hi)`，边界是完整三列键；界外值在求值时按列域
  自然裁剪。
- **标量比较**：列为 NULL 时结果恒为 UNKNOWN；非 NULL 整数按六种算子
  `= <> < <= > >=` 求值。
- **行值比较**：从左到右扫描，任一侧为 NULL 的位置不可比较并跳过；首个
  两侧都非 NULL 且不相等的位置决定大小。已在遇空之前定出的大小，不受其后
  NULL 影响。扫描结束若无决定位置：存在任一 NULL 则 UNKNOWN，否则按
  `=`/`<=`/`>=` 为 TRUE、`<>`/`<`/`>` 为 FALSE 处理全等行。
- **IS NULL / IS NOT NULL**：没有 UNKNOWN 结果。
- **AND / OR / NOT**：Kleene 三值逻辑（FALSE 主导 AND、TRUE 主导 OR、
  NOT 交换 TRUE/FALSE 且保留 UNKNOWN）。

## 公开 API

全部位于 `package pruner`，定义见 `types.go`：

| 名称 | 说明 |
| --- | --- |
| `Op` 及 `OpEQ/OpNE/OpLT/OpLE/OpGT/OpGE` | 比较算子 |
| `Value{Null, Int}` | 单列值；`Null=true` 时为 NULL |
| `Key [3]Value` | 三列键 |
| `Domain{Lo, Hi, Nullable}` | 单列整数闭区间及可空标记（32 位范围内） |
| `Partition{Lo, Hi}` | 半开 `[Lo, Hi)` 分区 |
| `Predicate` | 谓词接口，实现为 `And/Or/Not/ScalarCmp/RowCmp/IsNull` |
| `Witness{Partition, Key}` | 保留分区与其字典序最小见证键 |
| `Prune(partitions, doms, pred) []Witness` | 唯一入口函数，保持输入分区顺序 |

谓词节点：

- `ScalarCmp{Col, Op, Rhs}`：列与非 NULL 整数字面量比较。
- `RowCmp{Op, Rhs [3]Value}`：整行与字面量行比较，字面量行允许含 NULL。
- `IsNull{Col, Negated}`：`Negated=false` 为 IS NULL，`true` 为 IS NOT NULL。
- `And{Children}` / `Or{Children}` / `Not{Child}`：布尔组合，空 And 为
  TRUE、空 Or 为 FALSE。

### 最小示例

```go
doms := [3]pruner.Domain{
    {Lo: 0, Hi: 9, Nullable: true},
    {Lo: 0, Hi: 4, Nullable: false},
    {Lo: 1, Hi: 3, Nullable: false},
}
pred := &pruner.ScalarCmp{Col: 0, Op: pruner.OpGE, Rhs: 5}
kept := pruner.Prune(partitions, doms, pred)
```

## 实现要点（不枚举键）

1. **盒与区域**：每列取值表示为「可选 NULL 标记 + 整数闭区间」`colSet`，
   一个 `box` 是三列集合的笛卡尔积，`region` 是盒的并集。
2. **显式三态区域**：每个子谓词维护互不相交且覆盖全域的 TRUE / FALSE /
   UNKNOWN 三个区域。UNKNOWN 显式建模，使 NOT 能原样保留它；AND/OR 用
   Kleene 真值表对应的区域交并恒等式组合。
3. **叶子区域**：
   - 标量比较的 TRUE/FALSE 是单列整数区间，UNKNOWN 恰为该列 NULL 切片。
   - 行比较在每个可决定位置生成「前缀 NULL/等值选择 × 决定轴严格较小/
     较大半区 × 自由后缀」的盒覆盖；UNKNOWN 区域按「无可比不等位置且至少
     一处为 NULL」显式枚举为少量盒（列数固定为 3，盒数有界）。
   - 所有字面量先按列域裁剪，域外字面量产生空盒并被丢弃。
4. **见证搜索**：对每个 TRUE 盒在分区 `[Lo, Hi)` 内做字典序上取整
   （`ceilKey`），按轴匹配下界、失败时取严格更大值并将后缀重置为盒最小
   值，轴耗尽则向左进位；再用 `Hi` 做开区间排除。跨所有盒取最小者即分区
   的最小见证键。全过程只做端点算术，复杂度与域大小无关，可覆盖完整
   32 位整数范围。

## 运行方法

```sh
go test ./...          # 全部测试
go test -race ./...    # 带竞态检测
go vet ./...           # 静态检查
gofmt -l .             # 格式检查（无输出即合格）
```

仅依赖 Go 1.20 标准库，无外部依赖、无网络访问。

## 验证范围

所有输入均为本地合成数据，不接触真实账户、设备或外部系统，也不包含任何
攻击/利用/绕过类测试。

- `TestRandomMatchesBruteForce`（800 组随机）：随机生成可空/非空小整数域、
  含 NULL 的嵌套谓词（And/Or/Not/三类叶子）与多种半开分区，用独立的三值
  参考求值器逐键暴力枚举，断言保留分区集合与每个最小见证键完全一致。
- `TestThreeStateExhaustive`（200 组随机）：对每个合法键断言 TRUE/FALSE/
  UNKNOWN 区域恰好三分、无重叠无遗漏，并与参考求值器逐键一致。
- 手工边界与交错场景：
  - NULL 在比较中为 UNKNOWN、不被误保留；半开上界排除（`TestLessThan...`）。
  - IS NULL / IS NOT NULL 对非空列产生空区域，NOT 嵌套不会凭空制造见证
    （`TestNonNullableColumnIsNullPrunesAll`）。
  - 行比较首个不等位置决定、其后 NULL 无害、含 NULL 字面量的等比较恒为
    UNKNOWN（`TestRowCmp*`）。
  - NOT 只取 FALSE 区域、AND/OR 的三值主导关系。
  - 完整 32 位域（`MinInt32..MaxInt32`）下的端点、溢出守卫与跨列进位，
    包括 NULL 后缀进位（`TestFull32BitDomainNoEnumeration`、
    `TestLargeDomainWitnessWithCarry`、`TestCarryAcrossNullSuffix`）。
  - 多盒并集下字典序最小见证、空分区 `[k,k)` 与输入顺序保持。

随机测试的小域只用于建立参考答案；生产路径（区域构造 + 字典序上取整）
从不逐个枚举键，32 位大域用例专门验证这一点。
