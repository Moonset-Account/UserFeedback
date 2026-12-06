# 电子存证栏流与脚注归属比对报告

- 场景：综合合成场景：栏流/重编号/跨页脚注
- 总体结论：**✅ 存在一套共同的栏流与脚注归属，可逐字还原全部签认声明**
- 枚举到的可行解释数：2（枚举完整：是）
- 归属确定声明：4 项；存在分歧声明：0 项

## 一、归属确定的声明

#### 声明 `D1` —— 归属确定（2 个可行解释共同支持）

- 主落点：第1页·第1栏·框`A01`（块 `b-p1c1-1`）[🔗 点击复核页号/框号](notary-evidence://review?page=1&column=1&box=A01&block=b-p1c1-1)
- 归属块序列（1 块）：`b-p1c1-1`

> 逐字还原文本：

> 第一条 甲方应于三日内支付款项[1]。

复核核对项：
  - 逐字拼接 1 个物理块文本等于声明原文（19 字符，精确匹配）
  - 物理块 b-p1c1-1：第1页 第1栏 框A01（可点击复核链接 notary-evidence://review?page=1&column=1&box=A01&block=b-p1c1-1）
  - 注号锚点 a-d1（印刷注号 1）归属规范注释 N_ALPHA；脚注链 chain:fn-alpha 含片段 fn-alpha@第1页框F1
  - 该归属在 2 个可行全局解释中出现

#### 声明 `D2` —— 归属确定（2 个可行解释共同支持）

- 主落点：第1页·第2栏·框`B01`（块 `b-p1c2-1`）[🔗 点击复核页号/框号](notary-evidence://review?page=1&column=2&box=B01&block=b-p1c2-1)
- 归属块序列（1 块）：`b-p1c2-1`

> 逐字还原文本：

> 第二条 乙方应于七日内交付货物[1]。

复核核对项：
  - 逐字拼接 1 个物理块文本等于声明原文（19 字符，精确匹配）
  - 物理块 b-p1c2-1：第1页 第2栏 框B01（可点击复核链接 notary-evidence://review?page=1&column=2&box=B01&block=b-p1c2-1）
  - 注号锚点 a-d2（印刷注号 1）归属规范注释 N_BETA；脚注链 chain:fn-beta 含片段 fn-beta@第1页框F3
  - 该归属在 2 个可行全局解释中出现

#### 声明 `D3` —— 归属确定（2 个可行解释共同支持）

- 主落点：第1页·第1栏·框`A02`（块 `b-p1c1-2`）[🔗 点击复核页号/框号](notary-evidence://review?page=1&column=1&box=A02&block=b-p1c1-2)
- 归属块序列（2 块）：`b-p1c1-2` → `b-p2c1-1`
- 全部定位框：
  - 第1页·第1栏·框`A02`（块 `b-p1c1-2`）[🔗 点击复核页号/框号](notary-evidence://review?page=1&column=1&box=A02&block=b-p1c1-2)
  - 第2页·第1栏·框`C01`（块 `b-p2c1-1`）[🔗 点击复核页号/框号](notary-evidence://review?page=2&column=1&box=C01&block=b-p2c1-1)
- 依赖续接边：`e-body-d3`

> 逐字还原文本：

> 第三条 尾款[2]于验收后十日内结清。

复核核对项：
  - 逐字拼接 2 个物理块文本等于声明原文（19 字符，精确匹配）
  - 物理块 b-p1c1-2：第1页 第1栏 框A02（可点击复核链接 notary-evidence://review?page=1&column=1&box=A02&block=b-p1c1-2）
  - 物理块 b-p2c1-1：第2页 第1栏 框C01（可点击复核链接 notary-evidence://review?page=2&column=1&box=C01&block=b-p2c1-1）
  - 栏流续接边 e-body-d3：b-p1c1-2 → b-p2c1-1
  - 注号锚点 a-d3（印刷注号 2）归属规范注释 N_GAMMA；脚注链 chain:fn-gamma-head 含片段 fn-gamma-head@第1页框F2
  - 该归属在 2 个可行全局解释中出现
  - 同一物理落点下存在 2 种脚注链选择（候选续接边取舍不同），均满足 references 约束且不改变页/框落点：a-d3→chain:fn-gamma-head || a-d3→chain:fn-gamma-head>fn-gamma-cont，续接边fe-gamma

#### 声明 `D4` —— 归属确定（2 个可行解释共同支持）

- 主落点：第2页·第1栏·框`C02`（块 `b-p2c1-2`）[🔗 点击复核页号/框号](notary-evidence://review?page=2&column=1&box=C02&block=b-p2c1-2)
- 归属块序列（1 块）：`b-p2c1-2`

> 逐字还原文本：

> 第四条 本合同自双方签署之日起生效。

复核核对项：
  - 逐字拼接 1 个物理块文本等于声明原文（18 字符，精确匹配）
  - 物理块 b-p2c1-2：第2页 第1栏 框C02（可点击复核链接 notary-evidence://review?page=2&column=1&box=C02&block=b-p2c1-2）
  - 该声明未引用注号（references 为空），无需脚注归属
  - 该归属在 2 个可行全局解释中出现

---
复核链接使用 `notary-evidence://review?page=..&column=..&box=..&block=..` 协议，可由电子存证复核端接管并跳转到对应页号与框号；JSON 结果中同时给出结构化页/栏/框字段。