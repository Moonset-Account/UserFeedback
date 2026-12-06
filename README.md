# 有限域求和证明库（Finite-Field Sum-Check）

面向题面场景的**离线**实现：两个档案馆约定一个小素数 `p`、变量顺序、每个变量的次数上限，以及一个只由加法和乘法给出的公开多项式 `P`；承包方需要证明

\[
C=\sum_{b_1,\dots,b_n\in\{0,1\}} P(b_1,\dots,b_n)\pmod p
\]

所声称的总和。库实现了标准 **sum-check（求和校验）** 协议的证明生成、有序笔录生成与重放核验，并能定位笔录中**第一处**不合规则的步骤。

- 运行时：Node.js **v24.15.0**（本机实测 `node -v` → `v24.15.0`，darwin/arm64）
- 零第三方依赖：仅使用 Node 内置 `node:crypto`（SHA-256 挑战派生）
- 全部数据为本地合成数据，不联网、不接触真实账户/设备/外部系统

---

## 1. 题面要求与实现对应

| 题面要求 | 实现位置 |
| --- | --- |
| 事先约定小素数、变量顺序、每变量次数上限、加法/乘法公开多项式 | `createSpec()` + `E` AST 构造器（`src/spec.mjs`、`src/expression.mjs`） |
| 所求为多项式在全部零一输入上的值之和 | `computeClaim()` 枚举 `2^n` 个布尔赋值；证明协议逐轮压缩该求和 |
| 每轮承包方先给出单变量多项式 | `generateTranscript()` 中 `kind:"polynomial"` 步骤，系数按升幂存放 |
| 核验 `g(0)+g(1)` 与当前声明一致后才发放该轮独立挑战 | 核验器先重算端点规则，再按严格顺序校验 `endpoint-check` → `challenge` |
| 新声明取多项式在挑战点的值 | `kind:"claim-update"`，核验器重算 `g_i(r_i)` 并比对 |
| 末轮直接代入原始表达式核对 | `kind:"final-anchor"`：用完整挑战向量对原始 AST 求值并比对最终声明 |
| 可重放的有序笔录 | 纯 JSON 笔录 + 确定性种子挑战流 + `serialize/parse` + `transcriptFingerprint` |
| 拒绝跳轮、超出约定次数、缺失最终锚点 | 状态机逐步骤校验，错误码 `ROUND_SKIPPED` / `DEGREE_EXCEEDED` / `MISSING_FINAL_ANCHOR` 等 |
| 定位第一处不合规则的步骤 | `violation.stepIndex`（`steps` 数组下标；`steps.length` 表示末尾缺失位置）+ `code` + `round` |

---

## 2. 运行方法

```bash
# 运行全部测试（题面指定命令，在工作区根目录执行）
node --test tests/*.test.mjs

# 或使用 package.json 脚本（脚本内容同为 node --test tests/*.test.mjs）
npm test

# 运行可阅读的端到端示例（打印每一步数值与篡改定位）
node examples/demo.mjs
```

实测结果（本仓库当前代码，2026-12-07，Node v24.15.0）：

```
ℹ tests 54
ℹ pass 54
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms ~93
```

示例 `node examples/demo.mjs` 的关键实测输出（手算锚点完全一致）：

```
prime = 101 | variables = x, y | degreeBounds = 1, 1
C* = Σ_{x,y∈{0,1}} (xy + x + y + 3) mod 101 = 17
#1 round 1 polynomial in x: coeffs (low→high) = [ 7, 3 ]      # g1(X)=3X+7
#2 endpoint check: g(0)=7, g(1)=10, sum=17, claim=17, ok=true
#3 challenge r1 = 10
#4 new claim C1 = 37                                            # g1(10)=37
#5 round 2 polynomial in y: coeffs (low→high) = [ 13, 11 ]    # g2(Y)=11Y+13
#6 endpoint check: g(0)=13, g(1)=24, sum=37, claim=37, ok=true
#7 challenge r2 = 20
#8 new claim C2 = 31                                            # g2(20)=233≡31
#9 final anchor: P(10,20) = 31 | final claim = 31 | ok = true
Replay verification: valid = true | finalClaim = 31 | challenges = [ 10, 20 ]
Tampered coefficient [7,3] -> [7,4]:
  ENDPOINT_MISMATCH at stepIndex=1 (round 1)
Transcript with final anchor removed:
  MISSING_FINAL_ANCHOR at stepIndex=9
```

另做过 n=6、含嵌套乘法的合成规格冒烟（p=251，6 个变量）：`computeClaim`/生成/核验合计数毫秒级完成，核验 `valid=true`，笔录 26 步（=4·6+2）。

---

## 3. 快速上手

```js
import {
  E, createSpec, generateTranscript, verifyTranscript,
  serializeTranscript, parseTranscript,
} from './src/index.mjs';

// 1) 双方事先约定的公开规格
const spec = createSpec({
  prime: 101,                          // 小素数（库会校验素性）
  variables: ['x', 'y'],               // 变量顺序即轮次顺序
  degreeBounds: [1, 1],                // 每变量次数上限；也可传一个数字表示统一上限
  expression: E.add(                   // 公开多项式，只允许 +、*、常量、变量
    E.mul(E.var('x'), E.var('y')),
    E.var('x'), E.var('y'), E.const(3),
  ),
});
// spec.specHash 是规格的 SHA-256 指纹，笔录与约定通过它绑定。

// 2) 承包方生成完整有序笔录（默认确定性种子，可逐字节重放）
const transcript = generateTranscript(spec, { challenges: [10, 20] });
// 也可用 { seed: randomSeed() } 走 SHA-256 独立挑战流，
// 或传 challengeSource(roundIndex, ctx) 接入自己的挑战来源。

// 3) 复核方用“事先约定的 spec”重放笔录（不信任笔录内嵌的 spec）
const result = verifyTranscript(spec, transcript);
if (!result.valid) {
  console.error(result.violation.code, result.violation.stepIndex, result.violation.message);
} else {
  console.log(result.claim, result.finalClaim, result.challenges); // 17 31 [10,20]
}

// 4) 持久化 / 跨进程重放
const text = serializeTranscript(transcript);
const again = verifyTranscript(spec, parseTranscript(text));
```

---

## 4. 公开 API

入口：`import * as sc from './src/index.mjs'`（包名 `finite-field-sumcheck`，无 `package` 安装步骤时直接引用 `src/index.mjs`）。

### 规格与表达式

- `E.const(integer)`：域常量；负整数等任意安全整数会在规范化时 `mod p`。
- `E.var(name)`：变量节点，`name` 必须出现在 `spec.variables` 中且符合 `/^[A-Za-z_$][A-Za-z0-9_$]*$/`。
- `E.add(...nodes)` / `E.mul(...nodes)`：加法/乘法节点，至少一个子节点。
- `createSpec(raw)` → 规范化规格：
  `{ format:'finite-field-sumcheck-spec-v1', prime, variables:[...], degreeBounds:[...], expression:AST, specHash }`。
  - `prime` 必须是 ≥2 的整数且为素数（试除判定，适配小素数）。
  - `degreeBounds` 为非负整数（所有变量共用）或与 `variables` 等长的非负整数数组。
  - 对已规范化的 spec 再次调用是幂等的，`specHash` 不变。
  - 非法输入抛 `SpecError`（`code:'SPEC_INVALID'`）。

### 证明生成

- `computeClaim(spec)` → `number`：独立枚举全部布尔赋值得到的真实总和 `C*`（参考值；生成器默认用它作为初始声明）。
- `computeRoundPolynomial(spec, roundIndex0Based, previousChallenges)` → `number[]`：
  返回第 `i` 轮单变量多项式 `g_i` 的规范升幂系数（尾零裁剪；零多项式为 `[0]`）。
- `generateTranscript(spec, options?)` → transcript 对象（见第 5 节）。`options`：
  - `claim`：覆盖初始声明（默认真实总和；仅用于构造反例夹具，此时笔录的端点检查如实记录为失败，核验在第 1 轮即拒绝）。
  - `challenges: number[]`：显式挑战向量，长度必须等于变量数（测试与固定场景用）。
  - `challengeSource: (roundIndex, ctx) => integer`：自定义挑战来源。
  - `seed: string`：SHA-256 挑战流种子；省略时使用库内固定种子，因此**同一 spec 两次生成结果 `deepStrictEqual`**。
  - 若某轮诚实多项式次数超过约定上限，抛 `ProverError('DEGREE_BOUND_EXCEEDED')`。

### 核验

- `verifyTranscript(spec, transcriptOrJsonString)` → 判别结果：
  - 成功：`{ valid:true, prime, variables, claim, finalClaim, challenges, expressionValue, rounds:[{round,variable,degreeBound,polynomial,degree,endpoint,challenge,claimBefore,claimAfter}] }`
  - 失败：`{ valid:false, violation: TranscriptViolation }`，**不抛协议类异常**（JSON 解析失败等也返回结构化结果）；只有传入的 `spec` 本身非法时 `createSpec` 才会抛错（调用方编程错误）。
- `assertValidTranscript(spec, t)`：成功返回结果，失败抛出 `TranscriptViolation`。
- `TranscriptViolation`：`{ name, code, message, stepIndex, round, details }`。
  - `stepIndex` 为 `transcript.steps` 的数组下标；规格/信封/JSON 类错误为 `null`；末尾缺失锚点时为 `steps.length`（预期插入位置）。
- `ERROR_CODES`：全部错误码常量（见第 6 节表）。

### 笔录序列化与指纹

- `serializeTranscript(t)`：带缩进的 JSON 文本（末尾换行）。
- `parseTranscript(text)`：`JSON.parse` 并校验顶层为对象。
- `canonicalStringify(value)` / `canonicalize(value)`：键排序的稳定 JSON。
- `hashCanonical(value)`、`transcriptFingerprint(t)`：SHA-256 指纹（指纹覆盖 `format/version/specHash/claim/steps`）。

### 挑战与域工具

- `createSeededChallengeSource({prime, seed, specHash})` → `(roundIndex0Based) => r`；
  `deriveChallenge({prime, seed, specHash, round})`：带拒绝采样的 SHA-256→F_p 映射；
  `randomSeed(bytes=16)`：加密随机种子（`node:crypto.randomBytes`）。
- 域/多项式工具：`mod, isPrime, addMod, mulMod, powMod, evalPoly, normalizePoly, polyDegree, polyAdd, polyMul, polyEqual`；
  表达式：`evalExpression(node, env, p)`、`symbolicUnivariate(node, target, env, p)`、`normalizeExpression`。

---

## 5. 有序笔录格式（format v1）

顶层：

```jsonc
{
  "format": "finite-field-sumcheck-transcript",
  "version": 1,
  "spec": { /* createSpec 的完整规范化规格，含 specHash */ },
  "claim": 17,                 // 与 steps[0].claim 必须一致
  "challengePolicy": { "type": "seeded", "algorithm": "sha256-field-v1", "seed": "..." },
  "steps": [ /* 严格有序的步骤流，长度恒为 4n+2 */ ],
  "rounds": [ /* 生成器附带的便捷视图；核验只依据 steps */ ]
}
```

`steps` 的严格顺序（`seq` 必须等于数组下标）：

| 下标 | `kind` | 关键字段 | 含义 |
| --- | --- | --- | --- |
| 0 | `claim` | `claim` | 承包方声称的初始总和 C₀ |
| 每轮 4 步，轮 `r=1..n` | `polynomial` | `round, variable, degreeBound, coefficients` | 承包方给出的单变量多项式 g_r（升幂系数，F_p 余数） |
|  | `endpoint-check` | `round, endpoint0, endpoint1, endpointSum, expectedClaim, ok` | 核验方端点检查记录（核验器会全部重算，不信任 `ok`） |
|  | `challenge` | `round, value` | 该轮独立挑战 r_r |
|  | `claim-update` | `round, claim` | 新声明 C_r = g_r(r_r) |
| 最后 1 步 | `final-anchor` | `round:n, challenges:[r₁..rₙ], expressionValue, claim, ok` | 末轮原始表达式直接代入的最终锚点 |

n=2 时下标映射即示例中的 `0..9`；n=0（无变量常量多项式）时只有 `claim` 与 `final-anchor` 两步。

---

## 6. 核验规则与错误码（第一处不合规步骤）

核验器按上表顺序做单遍状态机重放，遇到的第一个违规立即返回，因此 `violation.stepIndex` 就是第一处不合规则的步骤位置：

| code | 触发条件 | stepIndex |
| --- | --- | --- |
| `MALFORMED_TRANSCRIPT` | 非 JSON 对象、JSON 解析失败、`steps` 非数组/为空等 | `null` 或 0 |
| `BAD_FORMAT` | `format`/`version` 不匹配 | `null` |
| `SPEC_MISMATCH` | 笔录内嵌 `spec.specHash` 与双方约定规格不一致（素数/变量顺序/次数上限/表达式任一不同） | `null` |
| `MALFORMED_STEP` | 步骤不是对象 | 对应下标 |
| `SEQ_MISMATCH` | 步骤 `seq` 与数组位置不符 | 对应下标 |
| `UNEXPECTED_STEP` | 该位置出现了语法顺序之外的步骤（如校验前出现 challenge、交错插入） | 对应下标 |
| `CLAIM_MALFORMED` | claim 不是安全整数域元素 | 0 或 update 下标 |
| `CLAIM_HEADER_MISMATCH` | 顶层 `claim` 与 claim 步骤不一致 | 0 |
| `ROUND_SKIPPED` | 期望第 r 轮多项式却遇到末尾/锚点/更大的轮号（跳轮、缺整轮块） | 期望位置或当前下标 |
| `ROUND_NUMBER_MISMATCH` | 轮次标签与约定位置不符（重复、倒序、check/challenge/update 标签错轮） | 对应下标 |
| `VARIABLE_MISMATCH` | 第 r 轮多项式的变量名不等于约定顺序第 r 个变量 | polynomial 下标 |
| `POLYNOMIAL_MALFORMED` | `coefficients` 非非空整数数组 | polynomial 下标 |
| `DEGREE_EXCEEDED` | 规范化后形式次数 `deg g_r > degreeBounds[r-1]` | polynomial 下标 |
| `ENDPOINT_MISMATCH` | `g_r(0)+g_r(1) ≠ 当前声明 C_{r-1}` | polynomial 下标 |
| `CHECK_RECORD_MISMATCH` | 记录的 endpoint-check 数值/`ok` 与重算结果不符 | endpoint-check 下标 |
| `CHALLENGE_MALFORMED` | 挑战不是合法域整数 | challenge 下标 |
| `CLAIM_UPDATE_MISMATCH` | 记录的新声明 ≠ `g_r(challenge)` | claim-update 下标 |
| `MISSING_FINAL_ANCHOR` | 全部轮次完成后没有锚点步骤 | `steps.length` |
| `ANCHOR_MALFORMED` | 锚点种类/轮号/挑战向量结构错误、表达式求值失败 | 锚点下标 |
| `ANCHOR_CHALLENGE_MISMATCH` | 锚点挑战向量与各 challenge 步骤记录不一致 | 锚点下标 |
| `FINAL_ANCHOR_MISMATCH` | `P(r₁..rₙ)` 重算值或最终 claim 与锚点记录不符 | 锚点下标 |
| `ANCHOR_RECORD_MISMATCH` | 锚点数值全对但 `ok !== true` | 锚点下标 |
| `EXTRA_STEPS` | 最终锚点之后仍有步骤 | 第一个多余步骤下标 |

测试 `tests/transcript-rules.test.mjs` 对每一类篡改都断言了**精确的 code 与 stepIndex**，并验证 `assertValidTranscript` 抛出同码异常；`tests/interleaving.test.mjs` 覆盖轮内事件换位、轮间块交错、两个独立会话笔录交叉合并等交错情形。

---

## 7. 数学与复杂度说明

- 诚实轮多项式由恒等式给出：

  \[
  g_i(X)=\sum_{b_{i+1},\ldots,b_n\in\{0,1\}}
  P(r_1,\ldots,r_{i-1},X,b_{i+1},\ldots,b_n)
  \]

  因而 `g_i(0)+g_i(1) = C_{i-1}`；令 `C_i = g_i(r_i)`，归纳到末轮有 `C_n = P(r_1,...,r_n)`，即最终锚点。
- 生成器用枚举尾部布尔赋值 + 对 `+/*` AST 做符号化一元多项式运算来精确构造 `g_i`，不做任何概率近似；系数运算用 `Number` 余数、乘法用 `BigInt` 防溢出。
- 复杂度（本离线实现）：证明生成约 `O(Σ_i 2^{n-i}·|AST|·d_i)`，初始求和 `O(2^n·|AST|)`；核验为 `O(Σ_i d_i + |AST|)`（端点/挑战求值与最终代入）。面向题面的“小素数、小规模合成参数”，并对枚举变量数设置了 22 的保护性上限（超出抛 `TOO_MANY_VARIABLES`，不会静默卡死）。

---

## 8. 测试与验证范围

测试文件（`node --test tests/*.test.mjs` 自动发现）：

1. `tests/field-expression.test.mjs`（7 项）：域运算/负零规范化/素性、BigInt 乘法对照、多项式运算与 Horner、AST 求值与符号化、`createSpec` 全部校验分支、规范指纹、挑战流确定性与值域。
2. `tests/honest-sumcheck.test.mjs`（11 项）：
   - 两组**手工数值锚点**（`P(x)=x` over F₅；`P(x,y)=xy+x+y+3` over F₁₀₁ 的每轮系数/端点/声明/锚点，数值见第 2 节）；
   - 次数恰好等于上限通过、更紧上限下生成器拒绝；
   - 边界：`n=0` 常量规格（仅 claim+anchor 两步）、`p=2`、挑战取 `0` 与 `p-1`、负常量规约；
   - 同种子逐字节可重放、默认种子确定性、不同种子挑战不同、自定义 challengeSource/固定挑战；
   - **24 组随机合成规格**（素数取自 `[2,3,5,7,11,13,17,23,29]`，变量 1..4，随机 +/* 树，次数上限取 AST 语法次数上界）：每组断言 `claim` 等于测试内独立暴力枚举预言机 `bruteForceClaim`、笔录形状、核验通过、JSON 重放通过；
   - 错误初始声明在第 1 轮下标 1 被拒。
3. `tests/transcript-rules.test.mjs`（28 项）：合法笔录/序列化；第 6 节全部拒绝码的篡改用例及精确 `stepIndex`；多缺陷时第一处生效；核验不修改输入且可重复；指纹稳定性与篡改敏感性。
4. `tests/interleaving.test.mjs`（8 项）：轮内 check/challenge/update 换位、轮间块提前插入、跨会话（不同素数/变量顺序）多项式穿插与合并、seq 乱序、字符串/对象重放一致性。

合计 **54 个测试全部通过（实测 `tests 54 / pass 54 / fail 0`）**。测试只使用 `tests/fixtures.mjs` 中的本地合成规格与独立参考枚举器。

**如实记录的局限**：

- 本次复核证据来自上述实际执行与断言；未做形式化可靠性/安全性证明，也未在真实档案馆数据或网络环境中运行。
- 默认挑战流是带固定/调用方种子的 SHA-256 确定性派生，服务于“可重放笔录”；若用于真实协议部署，挑战应由核验方在看到多项式后用加密随机源产生（库已提供 `randomSeed()` 与 `challengeSource` 注入点，且核验侧只信任笔录中记录的挑战值）。
- 枚举式证明生成器面向小规模参数；大规模实例需要插值/多元多项式等优化，不在本题范围内。

## 9. 目录结构

```
workspace/
├── package.json              # ESM 包定义，无 dependencies
├── README.md
├── .gitignore
├── examples/
│   └── demo.mjs              # 端到端可运行示例（正常 + 两类篡改定位）
├── src/
│   ├── index.mjs             # 公共 API 出口
│   ├── field.mjs             # F_p 运算与一元多项式
│   ├── expression.mjs        # +/* AST、校验、求值、符号化
│   ├── canonical.mjs         # 稳定 JSON 与 SHA-256
│   ├── challenges.mjs        # 独立挑战派生（SHA-256 + 拒绝采样）
│   ├── spec.mjs              # 约定规格、校验、specHash、格式常量
│   ├── prover.mjs            # 参考求和、轮多项式、笔录生成
│   ├── transcript.mjs        # 序列化/解析/指纹
│   └── verifier.mjs          # 有序笔录重放核验与第一违规定位
└── tests/
    ├── fixtures.mjs          # 合成规格、独立暴力预言机、随机树/PRNG
    ├── field-expression.test.mjs
    ├── honest-sumcheck.test.mjs
    ├── transcript-rules.test.mjs
    └── interleaving.test.mjs
```

## 10. 合规说明

本仓库是有限域求和校验协议的防御性核验库与本地功能测试，仅处理合成输入；不包含、也不生成任何攻击、入侵、漏洞利用或绕过载荷；不读取凭据、不访问网络目标、不上传材料、不安装依赖。
