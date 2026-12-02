# 门限份额换组（resharing）小模块

把一把阈值共享的私钥从一个 3 人组交给一个 5 人组，认证方始终只认同一把
签名公钥 `g^s`。整个模块只做防守性判断：发布、验证、对不上就拒绝，不包含
任何利用、攻击或规避载荷。

- 域 `F_p`、`p` 为素数
- 阶为 `q` 的循环子群，`q | p-1`，生成元 `g` 的阶恰为 `q`
- 新旧成员坐标是 `F_q` 中的非零元素
- 新旧门限 `old_threshold` / `new_threshold`
- 本轮选定的旧成员集合 `selected_old_points`（至少 `old_threshold` 个）

## 协议要点

设选定的旧成员集合为 `S`，`lambda_i` 是 `i` 关于零点在 `S` 上的拉格朗日系数。

1. 旧成员 `i` 计算 `lambda_i * f(x_i)`，把它作为自己新随机多项式 `h_i`
   （次数 `new_threshold-1`）的常数项。
2. `i` 发布逐项群承诺 `C_i = (g^{h_i,0}, ..., g^{h_i,d})`，私发 `h_i(x_j)` 给新成员 `j`。
3. 收件人检查 `g^{h_i(x_j)} == C_i(x_j)`，并检查常数项承诺与旧组公开承诺一致：
   `C_i[0] == E(x_i)^{lambda_i}`。
4. 新成员只在**同一轮、同一参与集合、全部选定旧成员**的有效贡献都到齐时，
   令 `share_j = sum_i h_i(x_j)`；缺任意一份就保留上一轮的份额。
5. 由于 `sum_i lambda_i f(x_i) = f(0) = s`，新组多项式满足 `H(0)=s`；
   新公开承诺 `N = prod_i C_i`，其中 `N[0] == g^s`。
6. 任意达到 `new_threshold` 的新份额都能重构出 `g^s`，与旧公钥逐位核对。

## 公开 API

| 对象 | 说明 |
| --- | --- |
| `reshare.PublicParameters` | 校验 `p,q,g`、坐标非零且互异、门限范围、选定集合 ⊆ 旧成员且 ≥ 旧门限。构造时把选定集合排序，保证各方消息逐字节一致 |
| `reshare.lagrange_at_zero` / `PublicParameters.lagrange_coefficient` | 关于零点的拉格朗日系数 |
| `reshare.Commitment` | 逐项群承诺；`evaluate()` 求值、`constant` 为常数项 |
| `reshare.SecretScalar` | 私钥标量；`repr`/`str`/`format` 永远输出 `<redacted>`，只能显式 `reveal()` |
| `reshare.Share` | `(point, SecretScalar)`，打印时只显示坐标 |
| `reshare.PublicShare` | 线上形式 `(point, g^share)`，不含标量 |
| `reshare.Dealer` | 选定旧成员；构造时核对旧份额与旧承诺，`contribute(rng, receivers)` 返回公开 `Contribution` 与私发 `SubShare` 字典 |
| `reshare.Receiver` | 新成员；`accept(Contribution, SubShare)` 逐项验证，`advance()` 完整则出新份额、缺份则回退上一轮份额 |
| `reshare.Contribution` | 单轮单成员的公开消息；`to_dict`/`from_dict` 可序列化，结构里不含任何标量 |
| `reshare.SubShare` | 私发子份额，打印已脱敏 |
| `reshare.new_public_commitment` | 从本轮贡献合成新公开承诺（要求恰好覆盖选定集合、同一轮、无重复） |
| `reshare.verify_new_group_key` | 检查 `N[0] == 原公钥` |
| `reshare.check_reconstructed_public_key` | 取任意 `new_threshold` 份额重构并与原公钥比对，只返回 `bool` |
| `reshare.reconstruct_secret` | 显式重构；少于门限时拒绝 |
| `reshare.assert_no_full_key_exposure` | 结构检查，拒绝任何携带完整 `SecretScalar`/`Share` 的外发载荷 |
| `reshare.demo` | 可重复的小域样例（两轮，第二轮可选让一名选定的旧成员缺席） |

所有异常派生自 `reshare.ReshareError`；`CollectionIncomplete`、`ContributionError`、
`DealerError`、`ShareIntegrityError`、`ExposureError` 等分别对应用途。

## 运行方法

```sh
python3 -m unittest discover -s tests -v      # 86 个测试
python3 -m reshare.demo_scenario               # 小域样例 + 公开 transcript
```

无第三方依赖，Python 3.11.6。

## 可重复小域样例

`p = 47`，`q = 23`，`g = 2`（模 47 的阶为 23）。**第 1 轮**：旧组 `{1,2,3}`
门限 2，`f(x) = 19 + 3x`；选定 `{1,2,3}`；新组 `{4,6,8,10,12}` 门限 3。
`g^19 mod 47 = 3` 是始终不变的原公钥，新公开承诺为 `[3, 18, 16]`，
任一 3 人子集（含 `{4,8,12}`）都能重构并核对出 3。**第 2 轮**：同一 5 人组成
旧组，选定 `{4,6,8}`，故意缺 `8` 的贡献——全体保留上一轮份额，不合成任何
子集。

## 验证范围（依据实际执行）

`python3 -m unittest discover -s tests -v`：86 个测试全部通过（0.012s）。
覆盖：

- **正常路径**：3→5 人换组完成，5 个新成员份额都与新承诺一致；所有
  `C(5,3)=10` 个新门限子集都重构出原公钥；两轮 demo 可重复（同 seed 同结果）。
- **边界**：门限 1、新门限高于/等于旧门限、选定子集小于旧组成员数、
  旧承诺长度等于旧门限；少于门限拒绝重构；参数非素数、`q` 不整除 `p-1`、
  生成元阶不对、坐标为零/重复/越界、`bool` 冒充 `int` 均报错。
- **交错/缺份**：缺一名/dealer、只缺某收件人的一份——该收件人保留上一轮份额，
  其余正常推进；无上一轮份额时 `CollectionIncomplete`。
- **伪造**：篡改子份额、篡改常数承诺、承诺次数不符、承诺元素不在子群、
  跨轮 `round_id`、跨参与集合、投递给他人、收件人不在名单、dealer 不在选定
  集合、重复接受，全部拒绝。
- **消息不含私钥**：`SecretScalar`/`Share`/`SubShare` 的三种字符串化都脱敏；
  transcript 与 `Contribution.to_dict()` 结构上不含标量、也不可达私发子份额；
  完整份额/标量放进外发结构会被 `ExposureError` 拦下；`check_reconstructed_public_key`
  只返回 `bool`，不返回标量。

未验证的方面：这是小域演示，未做侧信道/时序分析，也未用密码学安全随机源
（`random.Random` 仅用于可重复样例；真实部署需替换 `rng.randrange`）。
