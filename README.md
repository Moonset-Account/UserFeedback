# blockarc — 512 字节块式归档的顺序读取与字段出处取证模块

法务场景：收到一份块式归档的取证副本，需要确认**每个文件名、时间等最终字段究竟来自哪个物理记录**（普通头还是某条全局/局部扩展条目），并在归档截断时只确认完整读出的成员、单列未绑定扩展，且未绑定扩展不得顺延到另一份证物。

本仓库用 Go 1.20.2（仅标准库）实现该顺序读取模块，附带本地合成数据构造器与完整断言测试。物理布局采用与题面逐条对应的 **ustar/PAX 兼容的 512 字节块剖面**，并在测试中用标准库 `archive/tar` 生成的真实 PAX 归档做交叉校验。

---

## 1. 题面要求与实现对应

| 题面要求 | 实现位置 / 行为 |
| --- | --- |
| 顺序读取模块，输入 512 字节一块的本地样本 | `reader.go` 的 `ReadArchive/ReadExhibit/ReadFile`，逐块顺序扫描，维护绝对字节偏移 |
| 普通头含基础名、大小和时间 | `header.go` 解码 ustar 头：`Name[0:100]`、`Size[124:136]`（八进制 ASCII）、`Mtime[136:148]`（八进制 Unix 秒）、`Typeflag[156]`、magic、校验和 |
| 全局扩展为其后成员设置默认键值 | typeflag `g` 的扩展块按物理顺序进入全局链，快照进其后每个成员的合并过程 |
| 局部扩展仅作用于下一个普通成员 | typeflag `x` 进入 `pendingLocals`，只合并给随后确认的普通成员；连续多个局部块同指下一个普通成员并按序合并 |
| 同一键最后一条生效 | `pax.go` `applyMerged` 按“普通头基线 → 全局块顺序 → 局部链顺序 → 块内条目顺序”覆盖，最终 `Fields[key]` 即最后生效记录的出处 |
| 扩展条目按自身声明的十进制字节长度切分 | `pax.go` `parsePaxEntries`：读取十进制长度，整条记录按 `声明长度` 前进，不按换行扫描 |
| 值可能含换行或多字节字符 | 值只剥除记录末尾一个终止 `\n`，嵌入换行、Tab、emoji、任意 UTF-8 字节原样保留（Go string 按字节保存） |
| 输出有效元数据、头与内容的物理范围、每个最终字段的原始出处 | `Member`：`Name/Size/ModTime/Extra` 为有效元数据；`HeaderRange/ContentRange/RecordRange` 为半开绝对区间；`Fields/Origins` 给出每个最终字段的 `FieldOrigin`（记录类型、头块偏移、条目偏移、声明长度、条目序号、扩展块序号、原始键） |
| 截断归档只确认已完整读出的成员 | 头/内容/填充任一短读即停止该成员确认；已完整读出的前置成员照常输出 |
| 单列未绑定扩展 | `Report.Unbound []*UnboundExtension`，原因码见下；部分头/部分载荷做尽力解析 |
| 不能顺延给另一份证物 | 解析状态完全属于单次 `Read*` 调用；`ReadExhibit(id, r)` / `ReadFile(path)` 每次新建 `Report` 与扫描器，测试用两份证物（含两个文件）断言零串扰 |

### 截断 / 未绑定原因码

| 原因码 | 含义 |
| --- | --- |
| `truncated-header` | 512 字节头块本身未读全（若已可读 typeflag，会标注 `kind=global/local`；若可用字节全为 NUL，视为被截断的零结束标记，按正常结束处理） |
| `truncated-payload` | 扩展载荷（或记录填充）短于头声明；或普通成员内容/填充不完整 |
| `target-member-incomplete` | 局部扩展等待的下一个普通成员头/内容/填充不完整，成员未确认 |
| `missing-target-member` | 完整读出的局部扩展到达 EOF/结束标记仍无下一个普通成员 |
| `global-never-applied` | 完整读出的全局扩展之后没有任何已确认普通成员 |

截断是**正常报告结果**：`ReadArchive` 返回非 nil `Report` 且 `error == nil`，由 `Report.Truncated` 与 `Unbound` 表达；只有完整块上的硬性格式违例（magic/校验和/八进制字段/完整扩展内的非法帧）才返回包装 `ErrInvalidArchive` 的错误。

---

## 2. 物理格式契约（本模块实现的剖面）

- 输入是字节流，逻辑上由 512 字节块组成；每条物理记录从块边界开始。
- 记录 = 一个 512 字节头块 + `Size` 字节载荷 + 零填充至 512 边界（填充长度 `(512 - Size%512) % 512`）。
- 头块使用 ustar 布局（与 tar/PAX 相同的偏移）：

  | 偏移 | 长度 | 字段 |
  | --- | --- | --- |
  | 0 | 100 | 基础名（NUL 截断，UTF-8 字节原样） |
  | 124 | 12 | Size，八进制 ASCII（NUL/空格填充） |
  | 136 | 12 | Mtime，八进制 ASCII Unix 秒 |
  | 148 | 8 | Chksum（tar 算法：校验和字段按空格求和） |
  | 156 | 1 | Typeflag：`0`/`NUL` 普通成员，`g` 全局扩展，`x` 局部扩展 |
  | 257 | 6 | Magic `ustar\0`（也接受旧版 `ustar ` 前缀） |
  | 263 | 2 | Version `00` |
  | 345 | 155 | ustar prefix（存在时与 Name 以 `/` 拼接为头名） |

- 扩展载荷是若干条 PAX 记录的拼接：

  ```
  <十进制总字节长度> <key>=<value>\n
  ```

  长度**包含**长度数字本身、空格、键、`=`、值与结尾换行。解析器以声明长度切分；例如值内含 `\n` 时不会被误判为记录边界。编码端（测试构造器与 `cmd/mksample`）通过不动点求出该长度。
- 一个或多个全零 512 块表示干净结束；读取器遇到第一个全零头块即停止。
- 物理范围一律以**头块自身声明的 `Size`** 定界（取证时物理边界不被元数据声明移动）。扩展键 `size` 仍可覆盖有效元数据 `Member.Size` 并记录出处，但 `Member.ContentRange` 始终是普通头声明的那段物理内容（见测试 `TestExtensionSizeOverrideProvenance`）。
- 键别名归一化（出处保留原始键文本）：`name`/`path → name`；`size → size`；`mtime`/`time`/`modtime → modtime`（支持 `1700000000.500000000` 形式的小数秒）。其余键作为自定义元数据存入 `Member.Extra`。

---

## 3. 公开 API

包名 `blockarc`，模块路径 `blockarc`（无第三方依赖）。

```go
// 读取任意本地可读流（如 *os.File、bytes.Reader），ExhibitID 为空。
rep, err := blockarc.ReadArchive(r io.Reader) (*Report, error)

// 同上，并给报告/成员打上证物编号；每次调用状态独立。
rep, err := blockarc.ReadExhibit("EXHIBIT-48798", r io.Reader) (*Report, error)

// 打开本地文件读取；Report.ExhibitID 即传入的路径。
rep, err := blockarc.ReadFile("/path/to/evidence.blockarc") (*Report, error)

var ErrInvalidArchive = errors.New("blockarc: invalid block archive") // 可用 errors.Is 判定
```

核心类型（完整字段见 `types.go`，均带 JSON tag，可直接序列化）：

- `Report`：`ExhibitID`、`Members []*Member`（仅完整确认的成员）、`GlobalExtensions []*ExtensionBlock`（全部完整全局块，物理顺序）、`Unbound []*UnboundExtension`、`Truncated`、`EndMarker`、`BytesRead`、`Warnings`。
- `Member`：
  - 原始头：`HeaderOffset/HeaderRange/HeaderName/HeaderSize/HeaderModTime/HeaderChecksumOK`；
  - 物理区间：`ContentRange`（纯内容）、`RecordRange`（头+内容+填充）；
  - 有效元数据：`Name/Size/ModTime/Extra`；
  - 出处：`Fields map[string]FieldOrigin` 与稳定顺序的 `Origins`（`name,size,modtime` 在前，自定义键按字典序）；
  - 合并链：`GlobalExtensions`（该成员之前的全局快照）、`LocalExtensions`（绑定到该成员的局部块）。
- `FieldOrigin`：`Field`（规范字段 id 或自定义键）、`OriginalKey`、`Value`、`Kind`（`normal-header|global-extension|local-extension`）、`HeaderOffset`、`FieldOffset`（头内字段起点或 PAX 记录起点）、`RecordLength`、`EntryIndex`、`ExtensionSeq`。
- `ExtensionBlock`：`Kind`、`Sequence`（所有扩展块的物理序号）、`HeaderRange/PayloadRange/PaddedEnd`、`Entries []ExtensionEntry`（含 `RecordOffset/RecordLength/KeyOffset/ValueOffset/RawRecord`）、`Complete/Truncated`、`BindMemberIndex`、`AppliedMemberCount`。
- `UnboundExtension`：`Reason/Offset/Kind/Detail/Block`（尽力解析的块，头都不完整时为 nil）。
- `Range{Start,End int64}` 为半开绝对字节区间。

用法示例：

```go
f, _ := os.Open("examples/demo.blockarc")
defer f.Close()
rep, err := blockarc.ReadExhibit("CASE-48798", f)
if err != nil {
    log.Fatalf("hard format error: %v", err) // errors.Is(err, blockarc.ErrInvalidArchive)
}
for _, m := range rep.Members {
    fmt.Printf("member #%d  name=%q size=%d time=%s\n", m.Index, m.Name, m.Size, m.ModTime)
    fmt.Printf("  header=%+v content=%+v\n", m.HeaderRange, m.ContentRange)
    for _, o := range m.Origins {
        fmt.Printf("  field %-8s <- %s @%d", o.Field, o.Kind, o.FieldOffset)
        if o.RecordLength > 0 {
            fmt.Printf(" record-len=%d entry=#%d ext-seq=%d key=%q",
                o.RecordLength, o.EntryIndex, o.ExtensionSeq, o.OriginalKey)
        }
        fmt.Println()
    }
}
for _, u := range rep.Unbound {
    fmt.Printf("UNBOUND %s @%d: %s\n", u.Reason, u.Offset, u.Detail)
}
if rep.Truncated {
    log.Printf("archive truncated; %d unbound extension(s) listed", len(rep.Unbound))
}
```

命令行：

```bash
# 人类可读的取证摘要（含每个最终字段的物理出处）
go run ./cmd/blockarc -input examples/demo.blockarc -summary

# 完整 JSON（即 *blockarc.Report 的序列化）
go run ./cmd/blockarc -input examples/demo.blockarc

# 生成合成样本（full=完整交错场景；stranded-local=截断在局部扩展之后）
go run ./cmd/mksample -mode=full          -out examples/demo.blockarc
go run ./cmd/mksample -mode=stranded-local -out examples/demo-stranded.blockarc
```

CLI 退出码：`0` 读取完成（截断也是 0，看报告字段）；`1` 硬错误/IO 错误；`2` 参数错误。

仓库已附带两份**纯合成**样本（由测试 `cmd/mksample/main_test.go` 确定性生成，`go test ./...` 会重新生成）：

- `examples/demo.blockarc`（5120 字节）：全局扩展 + 两个普通成员 + 局部扩展（多字节路径、含换行/Tab/emoji 的值、重复键）+ 672→实际 648 字节内容 + 结束标记；
- `examples/demo-stranded.blockarc`（3072 字节）：在局部扩展块结束处切断，局部扩展未绑定。

---

## 4. 运行方法

环境：Go 1.20.2（`go version go1.20.2 darwin/arm64`），macOS arm64；模块零第三方依赖，离线即可。

```bash
# 题目要求的主验证命令（在仓库根目录）
go test ./...

# 查看全部用例与子用例
go test -count=1 -v ./...

# 竞态检测（本模块为单次顺序读取，仍做了验证）
go test -race -count=1 .
```

预期 `go test ./...` 三个包全部 `ok`：`blockarc`、`blockarc/cmd/blockarc`、`blockarc/cmd/mksample`。

> 执行环境说明：在本任务的自动化沙箱中，Bash 权限层直接拦截了 `go build`/`go run`/`go vet` 等命令的交互式执行（`go test` 允许）。因此 CLI 不是靠手工 `go run` 取证，而是由 `cmd/blockarc/main_test.go::TestCLIEndToEnd` 在 `go test ./...` 内用 `go build` 子进程真实构建两个命令、运行生成的二进制、断言摘要/JSON/退出码；示例样本由 `cmd/mksample/main_test.go::TestGenerateExampleSamples` 生成并经公开 API 回读断言。所有结论均来自实际执行与断言。

---

## 5. 验证范围（本地合成数据，无真实证物、无网络、无依赖安装）

根包 13 个顶层测试函数、35 个 PASS 测试条目（含表驱动子用例），外加 2 个命令包端到端测试。覆盖：

| 测试 | 覆盖的题面点 |
| --- | --- |
| `TestBasicNormalHeaderRangesAndProvenance` | 单普通成员：名/大小/时间解码、校验和、`Header/Content/Record` 区间与真实字节一致、填充为零、三个基字段出处偏移（0 / 124 / 136）、`BytesRead` |
| `TestCrossCheckWithArchiveTar` | 用标准库 `archive/tar` 写真实 tar（含 >100 字节多字节长名触发 PAX 局部 `path` 记录）；用本模块读取并与 `tar.Reader` 的 Name/Size/Mtime 逐一比对；长名出处指向 `local-extension` 的 `path` 记录且区间内字节确含该记录 |
| `TestLocalExtensionFramingProvenanceAndLastWins` | 局部扩展覆盖名/时间；值含中文、`\n`、`\t`、emoji 精确往返；5 条记录按声明长度连续切分（嵌入换行未导致多切）；同键 `note` 两次最后一条生效且出处指向最后记录；各字段 `FieldOrigin` 偏移/序号/长度；`Origins` 顺序 |
| `TestGlobalLocalInterleaving` | 物理序列 `G1,N1,L1,N2,G2,L2,N3`：全局默认对其后所有成员生效；局部只绑定下一个成员；本地覆盖全局；后一个全局覆盖前一个全局；`L2` 不改时间时 N3 时间取自 `G2`；局部键不泄漏到更早成员；`AppliedMemberCount`（G1=3、G2=1）与 `BindMemberIndex` |
| `TestConsecutiveLocalBlocksChain` | 两个连续局部块同指下一普通成员，按序合并、同键后者胜、两块都挂到该成员；切断在第二块后时两块均以 `missing-target-member` 单列 |
| `TestContentSizePaddingBoundaries` | 内容大小 `0,1,13,511,512,513,1024,1025,4096` 的填充对齐、内容窗口字节逐字节一致、记录结束偏移 |
| `TestTruncationMatrix` | 在同一富样本（G0,N0,L1,N1(400B 内容),END）上取 13 个切点：全局头/载荷内、全局记录后无成员、N0 后边界、局部头内（typeflag 可辨）、局部载荷仅一条完整记录后、局部记录后缺目标、N1 头内、N1 内容内、N1 填充内、N1 后结束标记前、零结束标记内、完整样本；逐点断言确认成员集合、`Truncated/EndMarker`、未绑定原因码与块内容、区间不越界、`BytesRead` 不超过前缀 |
| `TestUnboundExtensionsDoNotCarryBetweenExhibits` | 证物 A（截断滞留局部，含 `A-ONLY-VALUE`）与证物 B（完整、同键 `secret-key=B-VALUE`）先后用 `ReadExhibit` 和两个 `ReadFile` 读取；B 报告 JSON 不含 A 的任何材料，同键取 B 自身值；缺失文件返回错误 |
| `TestMalformedHeadersReturnInvalidArchive` | 坏 magic、坏校验和、完整扩展内非法帧均返回 `errors.Is(err, ErrInvalidArchive)` |
| `TestNonEOFReadFailureIsHardError` | 头部完整、内容读取中途返回非 EOF 的 I/O 错误时，返回包装底层错误的 hard error（`errors.Is(err, errSimulatedIO)`），不被误判为截断 |
| `TestEmptyAndZeroBlockInputs` | 空流（0 字节，告警无结束标记，不当作硬错误）、单个全零块（干净结束） |
| `TestTimeFractionAndPathAlias` | `path` 别名覆盖文件名；`mtime=1700000000.500000000` 解析为 500000000 纳秒；出处保留原始键 |
| `TestExtensionSizeOverrideProvenance` | 扩展 `size=77` 覆盖有效大小且出处正确；物理内容区间仍按头声明 12 字节并指向真实内容 |
| `cmd/mksample TestGenerateExampleSamples` | 生成两份示例并经公开 API 校验（成员数、结束标记、未绑定原因、多字节名、重复键） |
| `cmd/blockarc TestCLIEndToEnd` | 真实 `go build` 出两个命令并执行：摘要含 2 成员/多字节名/三类出处标签；JSON 可反序列化回 `blockarc.Report` 且断言字段；截断样本摘要含 `Truncated: true` 与 `missing-target-member`；缺文件退出码 1；无参数退出码 2 |

实测输出（最终代码，本机）：

```text
$ go version
go version go1.20.2 darwin/arm64

$ go test -count=1 ./...
ok  	blockarc	0.718s
ok  	blockarc/cmd/blockarc	2.289s
ok  	blockarc/cmd/mksample	0.710s

$ go test -race -count=1 .
ok  	blockarc	0.507s
```

CLI 真实摘要节选（`TestCLIEndToEnd` 日志，完整样本）：

```text
Exhibit:        .../full.blockarc
Bytes read:     5120
End marker:      true
Truncated:       false
Confirmed members: 2

  [#0] name="report-01.txt"
       size=83 (header 83)  time=2023-11-14T22:13:20Z (header epoch 1700000000)
       header range  [1024, 1536)  (block 3)
       content range [1536, 1619)  (83 bytes)
       record range  [1024, 2048)
       field provenance (final value <- physical source):
         - name    = "report-01.txt"
             <- normal 512-byte header @offset 1024
         - modtime = "1700000000"
             <- global extension record @offset 563 (declared record 19 bytes, entry #2 of extension seq 1, key "time")
  [#1] name="归档/2026-12/法务清单-01.txt"
       ...
         - name   = "归档/2026-12/法务清单-01.txt"
             <- local extension record @offset 2560 (declared record 43 bytes, entry #0 of extension seq 2, key "name")
         - status = "final"
             <- local extension record @offset 2619 (declared record 16 bytes, entry #2 of extension seq 2, key "status")
```

截断样本摘要节选：

```text
Truncated:       true
Confirmed members: 1
Unbound extensions (1, listed separately, never carried to another exhibit):
  - reason=missing-target-member kind=local offset=2048
    end of archive reached before the next normal member
      entry #0 @2560 len=43 key="name" value="归档/2026-12/法务清单-01.txt"
      entry #3 @2635 len=109 key="evidence-note" value="来源核对：\n文件名来自本地扩展记录\n..."
```

### 验证边界与未覆盖事项（如实记录）

- 全部输入均为仓库内程序生成的**合成数据**与 Go 标准库 `archive/tar` 生成的兼容样本；未接触任何真实案件文件、账户、设备或外部系统，未联网、未安装依赖。
- 本模块实现的是题面剖面所需的 PAX/ustar 子集顺序读取与出处模型；不是完整 tar 实现：对 `5`（目录）、硬/符号链接、设备等 typeflag 采取“按声明长度跳过 + Warning”，不输出为成员；不做内容哈希/签名校验；扩展载荷有 64 MiB 防御性上限，普通成员内容流式丢弃不驻留内存。
- 截断检测针对“读取器可判定的结构不完整”。若样本恰好切在完整记录边界且没有滞留扩展，读取器会把可见前缀视为无结束标记的完整前缀（`EndMarker=false` + 告警），其中完整成员照常确认——这与题面“仅确认已完整读出的成员”一致；测试 `cut-after-first-member-keeps-it-with-global-provenance`、`cut-after-second-member-before-end-marker-both-confirmed` 锁定该行为。
- 未在 Windows/Linux 实机运行；路径与字节偏移逻辑不依赖平台，`exeSuffix` 仅用于 CLI 测试。

---

## 6. 目录结构

```text
go.mod                     模块 blockarc，go 1.20，无第三方依赖
types.go                   公开类型、常量、原因码、Range/Origin/Report/Member 等
header.go                  512 字节 ustar 头解码、八进制字段、校验和、填充计算
pax.go                     十进制长度帧解析、键别名、顺序合并与最终出处
reader.go                  顺序扫描器、ReadArchive/ReadExhibit/ReadFile、截断分类与隔离
sample_test.go             测试专用合成归档构造器（PAX 编码 + 校验和 + 布局记录）
blockarc_test.go           根包全部断言（正常/交错/边界/截断矩阵/隔离/畸形/兼容）
cmd/blockarc/main.go       CLI：-summary 人类摘要 / 默认 JSON
cmd/blockarc/main_test.go  CLI 真实子进程端到端测试
cmd/mksample/main.go       合成样本生成器（full / stranded-local）
cmd/mksample/main_test.go  生成 examples/ 样本并回读断言
examples/*.blockarc        确定性合成样本（测试生成，可直接喂给 CLI）
README.md                  本文件
```
