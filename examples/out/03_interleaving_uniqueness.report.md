# 电子存证栏流与脚注归属比对报告

- 场景：交错合成场景：块争抢与唯一性消解
- 总体结论：**✅ 存在一套共同的栏流与脚注归属，可逐字还原全部签认声明**
- 枚举到的可行解释数：1（枚举完整：是）
- 归属确定声明：2 项；存在分歧声明：0 项

## 一、归属确定的声明

#### 声明 `D_A` —— 归属确定（1 个可行解释共同支持）

- 主落点：第2页·第1栏·框`PA2`（块 `pre-a2`）[🔗 点击复核页号/框号](notary-evidence://review?page=2&column=1&box=PA2&block=pre-a2)
- 归属块序列（2 块）：`pre-a2` → `shared-y`
- 全部定位框：
  - 第2页·第1栏·框`PA2`（块 `pre-a2`）[🔗 点击复核页号/框号](notary-evidence://review?page=2&column=1&box=PA2&block=pre-a2)
  - 第3页·第1栏·框`Y0`（块 `shared-y`）[🔗 点击复核页号/框号](notary-evidence://review?page=3&column=1&box=Y0&block=shared-y)
- 依赖续接边：`e-alt-da`

> 逐字还原文本：

> 甲方前置：共有条款内容。

复核核对项：
  - 逐字拼接 2 个物理块文本等于声明原文（12 字符，精确匹配）
  - 物理块 pre-a2：第2页 第1栏 框PA2（可点击复核链接 notary-evidence://review?page=2&column=1&box=PA2&block=pre-a2）
  - 物理块 shared-y：第3页 第1栏 框Y0（可点击复核链接 notary-evidence://review?page=3&column=1&box=Y0&block=shared-y）
  - 栏流续接边 e-alt-da：pre-a2 → shared-y
  - 该声明未引用注号（references 为空），无需脚注归属
  - 该归属在 1 个可行全局解释中出现

#### 声明 `D_B` —— 归属确定（1 个可行解释共同支持）

- 主落点：第1页·第1栏·框`X0`（块 `shared-x`）[🔗 点击复核页号/框号](notary-evidence://review?page=1&column=1&box=X0&block=shared-x)
- 归属块序列（2 块）：`shared-x` → `b-only-z`
- 全部定位框：
  - 第1页·第1栏·框`X0`（块 `shared-x`）[🔗 点击复核页号/框号](notary-evidence://review?page=1&column=1&box=X0&block=shared-x)
  - 第1页·第1栏·框`Z0`（块 `b-only-z`）[🔗 点击复核页号/框号](notary-evidence://review?page=1&column=1&box=Z0&block=b-only-z)

> 逐字还原文本：

> 共有条款内容。乙方专项说明。

复核核对项：
  - 逐字拼接 2 个物理块文本等于声明原文（14 字符，精确匹配）
  - 物理块 shared-x：第1页 第1栏 框X0（可点击复核链接 notary-evidence://review?page=1&column=1&box=X0&block=shared-x）
  - 物理块 b-only-z：第1页 第1栏 框Z0（可点击复核链接 notary-evidence://review?page=1&column=1&box=Z0&block=b-only-z）
  - 该声明未引用注号（references 为空），无需脚注归属
  - 该归属在 1 个可行全局解释中出现

---
复核链接使用 `notary-evidence://review?page=..&column=..&box=..&block=..` 协议，可由电子存证复核端接管并跳转到对应页号与框号；JSON 结果中同时给出结构化页/栏/框字段。