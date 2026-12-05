# badgetable — 双楼工牌号口述核验验收器

两栋楼的接待台共用一套身份核验系统：工牌号上的每个印刷符号都有一到三种
口述词串（读法），两栋楼各自用一套允许循环的有限状态机（FSM）定义合法
号段。本包解决两个问题：

1. **歧义验收**：判断是否存在两张**不同**的合法工牌（可属同一栋或分属
   两栋），它们各自存在一种完整切词方式，使两条口述词串逐词相同。
   同一张工牌自身的多种切词方式不算冲突。
2. **唯一还原**：无冲突时提供接口，把任意新录入词串还原为唯一工牌。

## 算法模型

### 1. 词级 NFA 展开

每套符号 FSM 按词表展开成词级非确定自动机：

- 原 FSM 状态成为“符号边界节点”；
- 一个含多个词的符号读音用若干**链状态**串起，每条链状态显式记录
  `(所属符号 owner, 下一词位置 pos)`，因此同步积的任一配置都能唯一
  确定双方各自正在读哪个符号，杜绝不同符号读音链之间的跨路径拼接；
- 读音首词边携带印刷符号，其余链边不携带。

### 2. 词同步笛卡尔积 + 按词 BFS

两台词级 NFA 做按词同步的笛卡尔积搜索：

- 每一步双方共同消费**同一个词**；
- 一方在符号边界节点读不出某词、而另一方可以消费时，前者可“空转”
  等待，但有三道闸门：必须停在节点（链状态不能空转）、该节点确实
  没有消费此词的任何真实边、且没有归属本方的未配对积压符号；
- 用一个长度有界的 FIFO 积压队列记录先完成符号一方的符号，等待
  落后方逐位配对，配对结果累计为 `differ`；
- 队列长度上界为词表最长读法的词数 K（落后方当前符号最多 K 个词
  必然完成并触发一次出队），与工牌号段总长度无关。

### 3. 有限性与循环支持

同步积配置 = `(双方 NFA 状态, differ, 双方是否已启动, 有界积压队列)`，
取值空间有限。因此即使 FSM 任意自循环、合法号段长度无上限，BFS 也必然
终止，**不依赖任何总位数上限**。

### 4. 命中判定与最短性

命中要求：双方停在符号边界节点且都接受、都真正消费过词、积压队列清空
（两条符号序列完成逐位对齐）、`differ` 为真。BFS 按词数推进，首个通过
词表真实性校验的命中即**词数最少的歧义**；同词数时按词串字典序与工牌号
稳定选取，结果确定可复现。

## 公开 API

| 名称 | 说明 |
| --- | --- |
| `type Lexicon map[rune][][]string` | 印刷符号 → 1~3 种口述词串 |
| `func (Lexicon) Validate() error` | 校验词表约束 |
| `type FSM` | 合法号段规则：`NumStates/Start/Accepting/Transitions`，转移允许循环 |
| `func (*FSM) Validate(Lexicon) error` | 校验状态机与词表一致性 |
| `func FindAmbiguity(Lexicon, *FSM, *FSM) (*Ambiguity, error)` | 找词数最少的听辨冲突；无冲突返回 `(nil, nil)` |
| `type Ambiguity` | `Words` 共同词串；`First/Second` 两张工牌及逐符号切法 |
| `type BadgeReading` | `Badge` 工牌号、`RuleSet` 来源规则集(1/2)、`Segments` 切词 |
| `func NewDecoder(Lexicon, *FSM, *FSM) (*Decoder, error)` | 普通解码器 |
| `func (*Decoder) Decode([]string) (BadgeReading, []BadgeReading, error)` | 唯一返回该读法；无匹配 `ErrNoMatch`；多工牌 `ErrAmbiguous` 并附候选 |
| `func (*Decoder) AllReadings([]string) []BadgeReading` | 枚举全部合法读法，按工牌号去重 |
| `func NewUniqueDecoder(...) (*UniqueDecoder, *Ambiguity, error)` | 先做无冲突验收，通过才返回唯一解码器，否则返回最短歧义与 `ErrAmbiguous` |
| `func (*UniqueDecoder) DecodeUnique([]string) (BadgeReading, error)` | 唯一还原 |

错误哨兵：`ErrEmptyLexicon`、`ErrEmptyPronunciation`、`ErrEmptyWord`、
`ErrTooManyPronunciations`、`ErrNullSymbol`、`ErrFSMEmpty`、
`ErrFSMUnknownState`、`ErrFSMSymbolNotInLexicon`、`ErrNoMatch`、
`ErrAmbiguous`、`ErrQueueOverflow`（内部不变量保护）。

## 运行方法

```bash
go test ./...          # 全部测试
go test -race ./...    # 竞态检测
go test -cover ./...   # 覆盖率
gofmt -l .             # 格式检查（应为空）
```

仅依赖 Go 1.20 标准库，无外部依赖，全部为本地离线测试，不访问网络、
不接触真实账户或设备。

## 验证范围

所有数据均为本地合成输入，覆盖题面要求的正常、边界与交错情形：

| 测试 | 覆盖点 |
| --- | --- |
| `TestUniquePronunciationsNoConflict` | 单词读法无冲突、循环长号段解码、无匹配报错、空号段 |
| `TestSameBadgeMultipleSegmentationsNotConflict` | 同一张工牌多种切词不算冲突，枚举按工牌号去重 |
| `TestInterleavingBoundaryConflict` | 符号边界错位的最短歧义、解码器报多候选、`UniqueDecoder` 拒绝构造 |
| `TestPureBoundaryShiftConflict` | 双方等长符号的纯切词边界错位，及长串唯一还原对照 |
| `TestIntraBuildingConflict` | 同一栋楼内部两张不同工牌冲突（规则集 1/1 配对） |
| `TestCyclicFSMNoConflictTerminates` | 自循环 FSM 无冲突时 BFS 自行终止、奇偶长度规则 |
| `TestCyclicFSMConflictShortestWords` | 循环可泵长冲突下仍返回词数最少者 |
| `TestPendingQueueMultipleSymbols` | 深度达 K-1 的多符号 FIFO 积压与配对、双向交错 |
| `TestValidationErrors` | 全部非法输入哨兵错误 |
| `TestUniqueDecoderLifecycle` | 无冲突系统的唯一解码全接口与来源规则集标注 |
| `TestFindAmbiguityDeterministic` | 重复调用结果完全一致 |
| `TestEmptyWordStringAndEmptyBadge` | 空词串、空号段不参与口述歧义 |
| `TestCrossCheckAgainstBruteForce` | 5 组规则下与独立朴素 DFS 枚举器的最短冲突交叉核对 |
| `TestSameBadgeSegmentationsNeverConflict` | 多读法符号的同号异切词强化验证 |

交叉验证用的朴素枚举器直接在“符号 FSM + 词表”层面暴力枚举有限深度内
全部（工牌, 词串）组合，与同步积 BFS 是两套独立实现；二者对最短冲突
词串、涉及工牌的结论在全部用例上一致。

### 已知边界

- 朴素枚举器是测试对照实现，只枚举有限符号深度；生产判定以同步积 BFS
  为准，后者对循环 FSM 的终止性由配置空间有界性保证。
- `FindAmbiguity` 返回词数最少的一条歧义；若同一最短词串对应多组工牌，
  按规则集配对顺序与工牌号字典序稳定返回其中一条。
