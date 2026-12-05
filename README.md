# labelcheck — 封存标本彩色标签复核器

一个离线、确定性的 Go 包，用来复核长期照明下褪色的封存标本彩色标签。

输入包括：制作时的候选色序、仪器已测得的一组可能褪色变换、现场校准色块，以及逐条采样的三通道区间。输出是：**所有仍可行的标签编号**，每个编号配一条具体走向（哪条色带、哪个混色比例）与混色凭据，以及**当前证据尚不能确定颜色的色带位置**。

## 模型（可直接映射到题面）

- **候选色序** (`CandidateSeq`)：一张颜色名 → 三通道参考值的表，加上若干候选标签；每个标签是按印刷顺序排列的色带名（`Label.Bands`）。
- **可能褪色变换** (`Transform`)：
  - `matrix`：`out = M·in`（行主序 3×3）；
  - `channel_scale`：`out = scale·in + offset`，逐通道独立，零 `scale` + 非零 `offset` 可表示整通道丢失。
  - `epsilon`：匹配预测值与实测区间时的绝对容差，默认 `1e-9`。
- **现场校准色块** (`Swatch`)：`Ref` 是褪色前参考色，`Obs` 是褪色后实测三通道区间。**任何可行变换必须先同时解释全部校准块**。
- **逐条采样** (`Sample`)：
  - `inside`：采样点落在某条色带内部；`Ord` 是该色带下标。
  - `boundary`：采样点落在色带 `Ord` 与 `Ord+1` 之间的边界；观测色是两者的有限混合，比例由 `Spec.Ratios` 给出的**有限集**决定（`Ratios` 是前一条色带的占比，后一条占 `1-Ratio`）。
  - `Channel.Low/High` 是每通道的闭区间；端点相等即精确匹配，`low>high` 一律拒绝。
- **扫头只向前**：采样按扫描顺序给出，`Ord` 必须非递减；出现回退直接判为非法输入（错误，而非“不可行”）。
- **同一个变换必须同时解释校准块和整条扫描**：对每个候选标签 × 每个通过校准的变换，逐点核对；任一采样不被解释，该（标签，变换）组合即被丢弃。

## 公开 API（包 `labelcheck`）

| 符号 | 作用 |
|---|---|
| `Solve(*Problem) (*Report, error)` | 主入口；先 `Validate`，再筛变换、逐标签走向、汇总。结果顺序确定。 |
| `(*Problem).Validate() error` | 校验所有不变量（未知颜色、反向/负区间、未知 kind、空比例集、非前进顺序等）。 |
| `ProblemFromJSON([]byte) (*Problem, error)` | 严格解码（`DisallowUnknownFields`）。 |
| `Main([]string, io.Writer, io.Writer) int` | 可复用的 CLI 入口，退出码 0/1/2/3。 |
| `(*Report).ViableLabels() []int` | 去重后的可行标签编号。 |
| `(*Report).String() string` | 稳定的可读摘要。 |

`Report` 关键字段：

- `Runs`：每个存活的（标签，变换）组合。`Evidence` 逐采样记录 `Colours`、`Predicted`、`Channel`，以及边界采样的 `MixRatios`（所有可解释比例）与 `MixRatio`（取最小的那条作为走向凭据）、`Pinned`（是否恰好一个比例可解释）。`AmbiguousBoundaries` 统计未定比例的边界采样数。
- `Undetermined`：证据不能确定颜色的色带位置，`Status` 为：
  - `mixed`：该色带只由未定比例的边界采样触及，局部颜色是未解混合；`PossibleColours` 给出仍可能的两侧颜色。
  - `unobserved`：没有任何采样触及该色带。
  - 有内部采样钉死、或仅由已定比例边界触及的色带，视为 `determined`，不出现在该列表。

## 运行方法

```sh
# 测试（本仓库唯一被实测执行的构建/验证路径）
go test ./...
go test -count=1 -race ./...

# CLI（示例）
go build ./cmd/labelcheck
./labelcheck testdata/example.json
./labelcheck -json testdata/example.json
```

> 注：本环境不允许 `go run` / `go build`，故 CLI 的可执行体未被直接运行；CLI 逻辑通过 `labelcheck.Main` 在 `labelcheck_test.go` 内以真实文件 I/O 与缓冲区实测（见下）。

## 验证范围（均为合成输入、本地离线）

`labelcheck_test.go` 覆盖并已实测通过：

- 纯色内部精确匹配、容差区间端点、内部不匹配即淘汰标签；
- 校准块筛选变换、必须解释**每一块**校准、矩阵变换的通过/被校准拒绝；
- 边界精确比例被钉死（`pinned`）、有限比例集中多个比例同时可解释（报出全部比例并标记 `mixed`）、比例不在有限集时整标签淘汰、边界混合同样经过全局变换；
- “同一变换必须解释整条扫描”（`TestSingleTransformMustExplainWholeScan`），以及两个标签同时可行；
- 扫头回退报错、同序停留允许；
- 未被采样的色带报 `unobserved`、仅由边界触及且比例已定则视为确定、内部已定的色带不被相邻未定边界误标；
- 校验错误集合、`ErrEmptyInput` 哨兵、JSON 往返与未知字段拒绝；
- CLI：正常文件、缺参、双路径、缺文件、`-json` 输出可解码。

**实测 CLI 输出**（`TestMainOutputSnapshot`，`testdata/example.json`，黑/灰/白标签，比例 0.25 = 0.25·黑 + 0.75·灰 = 0.375）：

```
viable labels: [0]
label 0 [black,grey,white] transform identity
  inside   ord=0 [black] r=0 pinned=true
  boundary ord=0 [black grey] r=0.25 pinned=true
  inside   ord=1 [grey] r=0 pinned=true
  inside   ord=2 [white] r=0 pinned=true
```

## 已知边界与限制（如实记录）

- 混合比例是**显式有限集**；未给出 `ratios` 或集合为空即非法输入，不做连续/网格近似。
- 未实现“变换之间的连续性/单调约束”等题面之外的额外假设；只按题面做“一个变换同时解释校准与整条扫描”。
- 未定义跨色带的全局通道丢失推断等未在题面出现的语义；`channel_scale` 仅做逐通道线性映射。
- 由于环境限制，`go build` / `go run` 未执行；可执行体的端到端启动路径未实测，仅实测了它调用的 `Main`。
- 仅使用合成数据；未接触真实账户、设备或外部系统，未联网、未安装依赖。
