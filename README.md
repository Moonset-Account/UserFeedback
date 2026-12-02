# 带噪测量凭证开封模块（fuzzy_unseal）

面向离线身份设备的凭证开封模块，采用"码字 ⊕ 测量"的辅助串（模糊承诺）结构，
容忍验证测量中的比特错位与未知位，且对调用方隐藏秘密消息与原测量。

## 方案

- **登记**：输入二进制生成矩阵 `G`（k 行 n 列）、秘密消息 `m`（k 位，k ≤ 14）、
  随机盐 `salt`、定长测量位串 `b`（n 位）。计算码字 `c = m·G (mod 2)`，
  辅助串 `w = c XOR b`。登记端只持久保存：
  - 辅助串 `w`
  - 盐 `salt`
  - 参数版本 `params_version`
  - 绑定账户与登记世代的消息校验摘要
    `SHA256(域分隔 | params_version | account | generation | salt | m)`

  秘密消息与登记测量不落地。

- **验证**：新测量允许比特翻转，并可用 `None` 标记未知位（不参与差异计数）。
  在全部 `2^k` 个合法消息中，筛选"已知位差异数 ≤ `max_known_diff`"的候选，
  再逐一用登记摘要确认。**恰好一个**消息同时通过距离判据与摘要确认时，
  才签发该账户本轮（`round_no`）成功回执；零个或多个通过均拒绝。
  已知位少于 `min_known_bits` 视为测量不足，直接拒绝。

- **回执**：仅含账户、世代、参数版本、轮次与回执标识
  `SHA256(域分隔 | params_version | account | generation | round | salt | digest)`，
  不含恢复出的消息与任何测量数据。重新登记（世代递增、换盐）后，
  旧世代签发的迟到回执被 `validate_receipt` 判为无效。

## 公开 API（`fuzzy_unseal.py`）

| 名称 | 说明 |
| --- | --- |
| `MAX_MESSAGE_BITS` | 消息位上限，14 |
| `EnrollmentRecord` | 登记记录（只含辅助串、盐、参数版本、摘要及长度参数） |
| `Receipt` | 验证成功回执（不含消息与测量） |
| `encode(message_bits, generator)` | 计算消息码字 `m·G (mod 2)` |
| `enroll(account, message_bits, measurement_bits, generator, *, salt=None, params_version="v1", generation=1)` | 登记，返回 `EnrollmentRecord`；`salt` 缺省时随机生成 |
| `verify(record, measurement, generator, *, max_known_diff, min_known_bits, round_no)` | 验证，唯一通过返回 `Receipt`，否则返回 `None`；测量中 `None` 为未知位 |
| `validate_receipt(record, receipt)` | 核对回执是否属于该登记记录（账户/世代/版本一致且标识匹配） |

内部辅助 `_distance_candidates` 仅供测试核对"最近码字不唯一"情形，不属于公开 API。

## 运行方法

无第三方依赖，Python 3.11.6：

```sh
python3 -m unittest discover -s tests -v
```

## 验证范围（本地合成数据）

测试位于 `tests/test_fuzzy_unseal.py`，使用 Hamming(7,4) 生成矩阵与
14 位单位矩阵样例，共 18 个用例，已实际执行全部通过：

- 码字编码与 `辅助串 ⊕ 码字 = 原测量` 的一致性；
- 正常登记/精确测量验证签发回执；
- 预算内的错位与未知位交错（翻转 1 位 + 2 个未知位）仍签发；
- 错位超出 `max_known_diff`、测量来自其他消息、非法测量取值均被拒绝；
- **最近码字不唯一但摘要消歧**：测量与两个码字的已知位差异数同为 1，
  两个消息都过距离判据，仅登记消息过摘要，照常签发；
- **测量不足**：已知位少于 `min_known_bits`（含全未知）拒绝；
- **重新登记后旧回执迟到**：世代递增并换盐后，旧回执对新记录无效，
  新回执对旧记录亦无效，跨账户回执同样被拒；
- 登记记录与回执的字段集合断言，确认消息与原测量不对调用方暴露；
- 消息位上限 14 的强制检查与 14 位消息全量（2^14 候选）往返验证。

未覆盖：真实设备测量数据、持久化介质与并发访问（模块为纯函数式内存实现）。
