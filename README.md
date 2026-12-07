# 共享分块区间摘要版本库

一个零依赖的 Node.js（ESM）实现：对整数样本序列计算长度、总和与非空最大连续段（含位置），用内容寻址分块共享多个不可变版本，支持在任意逻辑位置插入、剪下区段，并将区段按正序或倒序拼接到另一个版本。查询结果使用固定决胜规则，并可生成由所经分块摘要组成的离线查询凭据，供独立读取方仅凭公开版本根摘要与块校验值复核。

运行环境按题目要求使用 **Node.js v24.15.0**；仅使用 Node 内置的 `node:crypto`、`node:test` 等模块，不需要安装依赖，也不访问网络。

## 1. 结果语义与决胜规则

每个序列摘要为：

```js
{
  length: 7,                 // 样本数
  sum: 13n,                  // BigInt，避免大整数精度损失
  best: {
    sum: 14n,                // 最大非空连续段之和
    start: 2,                // 0-based 起点（含）
    end: 7,                  // 0-based 终点（不含）
    length: 5,               // end - start
  }                          // 空序列时 best === null
}
```

当多个非空连续段具有相同最大和时，严格按以下顺序决胜：

1. 起点 `start` 最早；
2. 若起点相同，长度 `length` 最短。

实现使用带前缀、后缀和最优段候选的可结合摘要状态。拼接两个分块时，跨越边界的最优段由左块最优后缀与右块最优前缀组成；前缀/后缀候选也按后续拼接所需的方向决胜规则保留。

倒序不是简单搬运正序最优段的坐标。每个分块同时计算正序和倒序折叠状态；倒序拼接时会反转分块顺序并翻转每个分块的方向。因此，并列最优段在反转后可能改到另一个起点，跨分块端点也可能产生新的更优段。

整数输入支持安全范围内的 `number`、任意精度 `bigint` 或十进制整数字符串。计算结果中的 `sum` 与 `best.sum` 是 `BigInt`；进入查询凭据的 DTO 使用十进制字符串，便于 `JSON.stringify` 和独立进程读取。

## 2. 运行测试

```bash
node --test tests/*.test.mjs
```

也可以使用：

```bash
npm test
```

本工作区已在 Node.js `v24.15.0` 下实际运行：

```text
ℹ tests 27
ℹ pass 27
ℹ fail 0
```

测试全部使用本地合成数据，不接触真实账户、设备或外部系统。

## 3. 快速示例

```js
import { Repository, verifyQueryProof } from './src/index.js';

const repo = new Repository({ chunkSize: 2 });

// 旧版本保持不可变。
const oldVersion = repo.createVersion(
  [5, -100, -100, 5, -100],
  { id: 'old-version' },
);

// 剪下整个区段；cutVersion 同时生成删除该区段后的新版本。
const cut = repo.cutVersion('old-version', 0, 5, {
  segmentId: 'whole-segment',
  versionId: 'old-version-cut',
});

// 另一个目标版本。
repo.createVersion([0], { id: 'target-version' });

// 把剪下的区段倒序拼到目标版本的位置 1（末尾）。
const newVersion = repo.spliceSegment(
  'target-version',
  1,
  cut.segment.id,
  { orientation: 'reverse', id: 'new-version' },
);

// 查询新旧版本。
const oldQuery = repo.queryVersion('old-version');
const newQuery = repo.queryVersion('new-version');

console.log(oldQuery.summary.best); // { sum: 5n, start: 0, end: 1, length: 1 }
console.log(newQuery.summary.best); // { sum: 5n, start: 2, end: 3, length: 1 }

// 生成凭据并交给不持有 Repository 的独立读取方校验。
const proof = JSON.parse(JSON.stringify(newQuery.proof));
const receipt = verifyQueryProof(proof, {
  rootDigest: newVersion.rootDigest,
  chunkChecksums: repo.publicChunkChecksums('new-version'),
});

console.log(receipt.ok); // true
console.log(receipt.result.best);
```

`new-version` 的逻辑序列是：

```text
[0, -100, 5, -100, -100, 5]
```

两个和为 `5` 的单元素最优段分别位于坐标 `2` 和 `5`；按“起点最早”选择坐标 `2`。这正是倒序后并列最优段可能更换起点的情况。

## 4. 公开 API

### `summarize(values)`

计算任意独立整数序列的区间摘要，返回 BigInt 形式的 `{ length, sum, best }`。

### `createRepository(options?)`

创建 `Repository`，等价于 `new Repository(options)`。

### `new Repository(options?)`

选项：

- `chunkSize`：初始建版本时每个分块的目标样本数，默认 `8`，必须是正整数。任意位置切割仍会在边界处拆分已有分块。

### 分块与版本

| API | 说明 |
| --- | --- |
| `repo.addChunk(values)` | 显式添加一个非空内容寻址分块；相同规范化整数内容得到相同校验值。 |
| `repo.getChunk(checksum)` | 返回公开分块信息与摘要 profile。 |
| `repo.createVersion(values, options?)` | 用 `options.id` 指定版本 ID，用 `options.chunkSize` 覆盖分块大小。返回冻结的版本记录 `{ id, rootDigest, length, parts }`。 |
| `repo.createSegment(values, options?)` | 从普通样本数组创建可拼接区段。 |
| `repo.getVersion(id)` / `repo.listVersions()` | 读取不可变版本记录。 |
| `repo.getSegment(id)` / `repo.listSegments()` | 读取已登记区段。 |
| `repo.getLogicalValues(versionId)` | 按各 part 方向展开，返回逻辑 `BigInt[]` 副本，主要用于本地核对。 |
| `repo.getSegmentLogicalValues(segmentId)` | 展开区段的逻辑序列。 |

版本的 `parts` 形如：

```js
[
  { chunk: '<chunk-checksum>', orientation: 'forward' },
  { chunk: '<chunk-checksum>', orientation: 'reverse' },
]
```

同一个 `chunk` 校验值可被多个版本、多个位置和不同方向引用；反转不会复制底层样本分块。

### 编辑操作

所有版本记录均不可变；编辑操作返回新的版本记录，旧版本仍可查询。

```js
repo.cutSegment(versionId, start, end, options?)
```

按半开区间 `[start, end)` 剪下区段。位置基于展开方向后的逻辑整数序列。若边界落在某个分块内部，会把该分块拆成两个新的内容寻址分块。返回：

```js
{ segment, remainingParts }
```

`options.segmentId` 或 `options.id` 可指定区段 ID。

```js
repo.cutVersion(versionId, start, end, options?)
```

在 `cutSegment` 基础上，用 `remainingParts` 创建一个新的不可变版本。`options.versionId` 或 `options.id` 指定新版本 ID。返回：

```js
{ version, segment }
```

```js
repo.insertValues(versionId, index, values, options?)
```

在逻辑位置 `index` 插入整数数组；`options.id` 指定新版本 ID，`options.chunkSize` 控制插入样本的分块大小。空数组返回原版本。

```js
repo.spliceSegment(targetVersionId, position, segmentId, options?)
```

把已登记区段拼接到目标版本的 `position`。`options.orientation` 为 `'forward'`（默认）或 `'reverse'`；`options.id` 指定新版本 ID。

倒序实现为：先反转区段 part 的顺序，再把每个 part 的 `forward/reverse` 方向翻转。这等价于反转整个区段的逻辑样本序列。

```js
repo.moveSegment(options)
```

一次性工作流：

```js
repo.moveSegment({
  sourceVersionId,
  start,
  end,
  targetVersionId,
  at,
  orientation: 'forward' | 'reverse',
  segmentId,
  cutVersionId,
  newTargetVersionId,
});
```

返回 `{ cutVersion, segment, targetVersion }`。源版本本身不会被修改；`cutVersion` 是删除区段后的新版本，`targetVersion` 是拼接后的目标新版本。

### 查询与凭据

```js
const query = repo.queryVersion(versionId);
// query = { version, summary, proof }

const segmentQuery = repo.querySegment(segmentId);
// segmentQuery = { segment, summary, proof }
```

`summary` 是 BigInt 形式的本地计算结果；`proof` 是可 JSON 序列化的查询凭据：

```js
{
  format: 'query-credential/v1',
  tieBreak: ['maximum-sum', 'earliest-start', 'shortest-length'],
  subject: { kind: 'version', id: 'new-version' },
  rootDigest: '<version-root-sha256>',
  result: {
    length: 6,
    sum: '-290',
    best: { sum: '5', start: 2, end: 3, length: 1 },
  },
  traversal: [
    {
      position: 0,
      orientation: 'forward',
      chunkChecksum: '<chunk-checksum>',
      chunkSummary: {
        format: 'integer-chunk-profile/v1',
        samplesDigest: '<sha256 of normalized raw samples>',
        length: 1,
        forward: { length, sum, prefix, suffix, best },
        reverse: { length, sum, prefix, suffix, best },
        checksum: '<sha256 of the profile without checksum field>',
      },
    },
    // ...按版本顺序经过的全部分块
  ],
}
```

`repo.publicChunkChecksums(versionId?)` 返回该版本引用的去重块校验值；不传版本 ID 时返回仓库内全部分块校验值。`repo.anchors(versionId)` 返回 `{ rootDigest, chunkChecksums }`，便于本地测试；真实独立读取方应从公开渠道获得这两个锚点。

### 独立校验

```js
import { verifyQueryProof } from './src/index.js';

const verification = verifyQueryProof(proof, {
  rootDigest: '<public-version-root-digest>',
  chunkChecksums: ['<public-block-checksum>', /* ... */],
});

if (!verification.ok) {
  throw new Error(verification.errors.join('\n'));
}
console.log(verification.result); // BigInt 形式的重算摘要
```

`chunkChecksums` 也接受 `Set`、`Map` 或普通对象键。校验过程不访问 `Repository`、不读取原始样本、不联网，且只进行一次顺序折叠：

1. 检查凭据格式与决胜规则；
2. 重算每个分块 profile 的 SHA-256 校验值，并与 `chunkChecksum` 及公开块校验值集合比对；
3. 按 `traversal` 顺序的 `{ checksum, orientation }` 重算版本根摘要，并与公开 `rootDigest` 比对；
4. 从每个 profile 的 `forward` 或 `reverse` 折叠状态恢复候选摘要；
5. 按凭据顺序用同一个 tie-aware  monoid 折叠；
6. 将重算结果与凭据中的 `result` 做规范化比较。

`verifyQueryProof` 对被篡改的凭据返回 `{ ok: false, errors }`，而不是依赖调用方捕获异常。

## 5. 校验链与共享分块设计

- **原始样本承诺**：`samplesDigest` 对规范化为十进制字符串的整数数组计算 SHA-256，因此 BigInt 与安全整数不会因 `Number` 精度或键顺序产生歧义。
- **分块摘要校验值**：`checksum` 对包含 `samplesDigest`、长度以及正/倒序折叠状态的 canonical profile 计算 SHA-256。凭据只携带摘要状态，不携带原始样本数组。
- **版本根摘要**：`rootDigest` 对有序的 `{ checksum, orientation }` 列表计算 SHA-256。版本顺序、分块顺序和方向任一改变都会改变根摘要。
- **共享**：分块以 profile 校验值为键。相同样本块、切割产生的相同切片、多个版本引用的同一块都只保存一份记录；反转只增加方向引用，不复制底层块。
- **任意边界**：切割或插入位置可以位于分块内部；`splitPartsAt` 按逻辑方向展开该块，在偏移处生成两个新的内容寻址块，并用两个正向 part 替换原 part。已有边界和未拆分的反向引用保持不变。

该凭据是离线完整性与可复核性机制，不包含数字签名、身份认证或防重放状态；它证明凭据中的摘要与公开根/块校验锚点一致并能重算出声明结果。

## 6. 测试与验证范围

`tests/` 下有四个测试文件，共 27 个测试：

- `tests/summary.test.mjs`
  - 基础长度、总和、位置；
  - 空序列、全负数、零值；
  - `(最大和, 最早起点, 最短长度)` 决胜；
  - 反转后并列最优段更换起点；
  - 跨分块端点产生更优段；
  - `2^63` 级 BigInt 精度；
  - 400 组随机序列与随机切分的 monoid 对拍；
  - 长度 `0..7` 的全部 `3^length` 个 `[-1,0,1]` 序列及其反转的穷举对拍；
  - 非法整数输入。
- `tests/repository.test.mjs`
  - 分块大小、确定性根摘要、相同分块共享；
  - 旧版本在切割/创建新版本后保持不变；
  - 任意位置、起点、末尾和分块内部插入；
  - 跨块切割、正序/倒序拼接及精确逻辑序列；
  - `moveSegment` 工作流；
  - 非法范围、位置、方向、重复 ID；
  - 7 个交错版本组成的合成编辑链，逐个比较逻辑序列、摘要和凭据。
- `tests/proof.test.mjs`
  - JSON 序列化后由仅导入校验函数的读取方验证；
  - 空版本与空块校验集合；
  - 篡改结果、篡改分块摘要、错误根摘要、未公开块校验值、重排 traversal；
  - 倒序拼接凭据；
  - `Set`/`Map` 锚点。
- `tests/interleaving.test.mjs`
  - 3 个固定随机种子、每轮 24 次交错操作；
  - 操作包括新建版本、任意位置插入、任意范围切割、正/倒序区段拼接；
  - 每个新版本立即与参考数组模型和暴力摘要对拍并验证凭据；
  - 结束后检查所有旧/新版本的逻辑序列、不可变根摘要、摘要和凭据。

这些测试均为本地合成输入和普通功能/完整性断言；没有生成或运行攻击、漏洞利用、绕过载荷，也没有联网或安装第三方依赖。

## 7. 文件结构

```text
src/
  canonical.js    # 确定性 canonical JSON 与 SHA-256
  summary.js      # BigInt 整数、tie-aware 最大子段 monoid、DTO、暴力 oracle
  proof.js        # 版本根摘要、凭据构造与独立校验
  repository.js   # 内容寻址分块、不可变版本/区段、编辑与查询
  index.js        # 公开出口
tests/
  summary.test.mjs
  repository.test.mjs
  proof.test.mjs
  interleaving.test.mjs
package.json
README.md
```

## 8. 已知边界

- 当前实现为进程内仓库，不包含持久化存储或网络服务；查询凭据本身是可序列化、可离线验证的。
- `queryVersion` / `querySegment` 为整个版本或整个区段生成全量 traversal 凭据；任意 `[start,end)` 编辑范围由切割 API 处理，独立 `summarize(values)` 可对任意数组区间计算摘要。
- 哈希使用 Node 内置 SHA-256；校验依赖调用方正确发布并保管 `rootDigest` 与块校验值锚点。
