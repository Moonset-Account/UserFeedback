# 电子存证栏流与脚注归属比对报告

- 场景：歧义合成场景：两处可核对落点
- 总体结论：**✅ 存在一套共同的栏流与脚注归属，可逐字还原全部签认声明**
- 枚举到的可行解释数：2（枚举完整：是）
- 归属确定声明：1 项；存在分歧声明：1 项

## 一、归属确定的声明

#### 声明 `D_FIX` —— 归属确定（2 个可行解释共同支持）

- 主落点：第4页·第1栏·框`Z1`（块 `fix-z`）[🔗 点击复核页号/框号](notary-evidence://review?page=4&column=1&box=Z1&block=fix-z)
- 归属块序列（1 块）：`fix-z`

> 逐字还原文本：

> 本确认书经双方签章后生效。[1]

复核核对项：
  - 逐字拼接 1 个物理块文本等于声明原文（16 字符，精确匹配）
  - 物理块 fix-z：第4页 第1栏 框Z1（可点击复核链接 notary-evidence://review?page=4&column=1&box=Z1&block=fix-z）
  - 注号锚点 a-fix（印刷注号 1）归属规范注释 N_FIX；脚注链 chain:fn-fix 含片段 fn-fix@第4页框FZ1
  - 该归属在 2 个可行全局解释中出现

## 二、归属存在分歧的声明（列出两种可核对的不同落点）

### 声明 `D_AMB`：在 2 种归属、2 个不同落点中未能唯一确定

#### 候选落点 1

##### 声明 `D_AMB` 候选 1 的归属证据（1 个可行解释支持）

- 主落点：第2页·第1栏·框`X1`（块 `amb-x`）[🔗 点击复核页号/框号](notary-evidence://review?page=2&column=1&box=X1&block=amb-x)
- 归属块序列（1 块）：`amb-x`

> 逐字还原文本：

> 争议金额为人民币壹佰万元整[1]。

复核核对项：
  - 逐字拼接 1 个物理块文本等于声明原文（17 字符，精确匹配）
  - 物理块 amb-x：第2页 第1栏 框X1（可点击复核链接 notary-evidence://review?page=2&column=1&box=X1&block=amb-x）
  - 注号锚点 a-amb-x（印刷注号 1）归属规范注释 N_AMB；脚注链 chain:fn-amb-x 含片段 fn-amb-x@第2页框FX1
  - 该归属在 1 个可行全局解释中出现

#### 候选落点 2

##### 声明 `D_AMB` 候选 2 的归属证据（1 个可行解释支持）

- 主落点：第3页·第2栏·框`Y1`（块 `amb-y`）[🔗 点击复核页号/框号](notary-evidence://review?page=3&column=2&box=Y1&block=amb-y)
- 归属块序列（1 块）：`amb-y`

> 逐字还原文本：

> 争议金额为人民币壹佰万元整[1]。

复核核对项：
  - 逐字拼接 1 个物理块文本等于声明原文（17 字符，精确匹配）
  - 物理块 amb-y：第3页 第2栏 框Y1（可点击复核链接 notary-evidence://review?page=3&column=2&box=Y1&block=amb-y）
  - 注号锚点 a-amb-y（印刷注号 1）归属规范注释 N_AMB；脚注链 chain:fn-amb-y 含片段 fn-amb-y@第3页框FY1
  - 该归属在 1 个可行全局解释中出现

<details><summary>该声明的全部不同落点</summary>

- 第2页·第1栏·框`X1`（块 `amb-x`，支持解释 1 个） [第2页·第1栏·框X1](notary-evidence://review?page=2&column=1&box=X1&block=amb-x)
- 第3页·第2栏·框`Y1`（块 `amb-y`，支持解释 1 个） [第3页·第2栏·框Y1](notary-evidence://review?page=3&column=2&box=Y1&block=amb-y)

</details>

---
复核链接使用 `notary-evidence://review?page=..&column=..&box=..&block=..` 协议，可由电子存证复核端接管并跳转到对应页号与框号；JSON 结果中同时给出结构化页/栏/框字段。