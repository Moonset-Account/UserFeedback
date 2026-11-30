# framebridge —— 合成 ABI 调用帧桥接库

在两套**合成 ABI**之间往返转交同一次函数调用：对源帧解出与平台无关的逻辑
实参，再按目标 ABI 的寄存器分组、传参规则、对齐与字节序重新生成目标帧，
最后把被调端的返回值映射回源帧。全部为纯 Python 3.11 标准库实现，无第三
方依赖，不读取任何凭据、不联网、不包含真实平台的利用代码。

## 目录结构

```
framebridge/
├── __init__.py     公开 API 汇总导出
├── types.py        类型树：Int/Float/Array/Struct，自然对齐布局、HFA 判定
├── abi.py          ABI 描述：寄存器分组、落栈策略、字节序、变参规则、RSA
├── signature.py    函数签名：固定形参、可变参数（...）、返回类型
├── frame.py        物理帧：寄存器槽、栈内存、寄存器保存区（RSA）、sret
├── allocate.py     类型分块与参数落位（整组落栈 / 逐块拆分）
├── encode.py       逻辑值 ↔ 物理帧编解码、填充掩码、回程返回值
└── bridge.py       源帧解码 → 目标帧生成 → 回程结果映射
tests/              unittest 测试（75 个用例）
```

## 两套内置合成 ABI

| 维度 | `north_abi()`（北端） | `south_abi()`（南端） |
| --- | --- | --- |
| 字节序 | 小端 little | 大端 big |
| 整数/浮点寄存器槽 | 8 / 8（槽宽 8 字节） | 6 / 6 |
| 落栈策略 | `all_or_nothing`（一块放不下，整参落栈） | `split`（逐块拆分，寄存器与栈混合） |
| HFA 连续浮点槽上限 | 4 | 2（超出则退化为 8 字节切块） |
| 大返回值阈值 | >16 字节走隐藏指针 | >12 字节走隐藏指针 |
| 变参寄存器使用 | 可继续消耗寄存器 | 变参整组走栈 |
| 变参提升 | 窄整数→i32，f32→f64 | 同左 |
| RSA 寄存器保存区 | 8+8 槽快照 | 6+6 槽快照 |

两者刻意不同，因此同一签名在两端会产生不同落位，能真正验证桥接而非
简单搬运。也可以用 `ABI(...)` 自定义更窄的 ABI 做边界测试。

## 公开 API

### 类型树（`framebridge.types`，顶层包亦导出）

- 标量单例：`i8 i16 i32 i64 u8 u16 u32 u64 f32 f64`
- `Int(width, signed)`、`Float(width)`：宽度受校验的标量
- `Array(element, count)`：定长数组
- `Struct(name, [(字段名, 类型), ...])`：C 风格自然对齐布局，自动计算
  字段 `offset`、整体 `size`/`alignment` 与首尾填充；`Field` 描述具名字段
- `walk_leaf_ranges(t)`、`float_leaves(t)`：叶子遍历与 HFA 判定
- 逻辑值约定：标量用 `int`/`float`，数组用等长序列，结构体用字段名 `dict`

### ABI 与签名

- `ABI(...)`、`north_abi()`、`south_abi()`；分组常量 `INT`/`FLT`，
  策略常量 `SPILL_ALL`/`SPILL_SPLIT`
- `Signature(params, return_type=..., variadic=...)`、`Param(type, variadic)`

### 落位与编解码

- `classify_parts(t, abi)`：类型 → `Part` 块列表（HFA 每浮点叶子一块；
  混合聚合按 8 字节切块，混合块归整数组）
- `allocate(signature, abi)` → `Plan`：每个实参的 `ArgEntry`（`Part`+`Loc`）、
  `sret_loc`、栈大小、是否需要 RSA
- `needs_sret(return_type, abi)`：大返回值判定
- `serialize(t, value, abi)` / `deserialize(t, raw, abi)`：字节级编解码
  （填充确定写 0，字节序由 ABI 决定）
- `mask_padding(t, raw)`：屏蔽填充字节得到规范字节串
- `equal_values(t, a, b, abi=None)`：逻辑值比较，**填充不参与**，浮点按
  位模式比较
- `encode_frame(plan, values, sret_memory=None)` / `decode_frame(plan, frame)`
- `encode_return(...)` / `decode_return(...)`：回程返回值（寄存器或 sret 缓冲）

### 桥接（`framebridge.bridge`）

- `Bridge(source_abi, target_abi)`
  - `build_source_frame(signature, values)`：构造源端物理帧
  - `translate(signature, source_frame)`：源帧 → 逻辑实参 → 目标帧
  - `map_return(signature, source_frame, target_frame)`：回程结果映射并自洽校验
  - `round_trip(signature, values, callee=None)`：一次完整往返，返回
    `BridgeResult`（逻辑实参、两侧帧、两侧计划、回程返回值）
- 模块级便捷函数 `round_trip(signature, values, source_abi, target_abi, callee)`
- 物理帧 `Frame` 与稀疏内存 `Memory`（栈参数区、独立 sret 缓冲区）

## 使用示例

```python
from framebridge import (
    Bridge, north_abi, south_abi, Signature, Param,
    Struct, i64, f64, i32, f32,
)

mixed = Struct("Mixed", [("a", i64), ("b", f64), ("c", i32)])
big_ret = Struct("BigRet", [("r0", i64), ("r1", i64), ("r2", i64)])

# sret 先吃一个整数槽，8 个 i64 只剩 7 槽 —— 恰好差一槽
sig = Signature([i64] * 8, return_type=big_ret)
values = [1, 20, 300, 4000, 50000, 600000, -(7**12), -(2**62)]

bridge = Bridge(north_abi(), south_abi())
result = bridge.round_trip(
    sig, values,
    callee=lambda args: {"r0": args[0] + args[1],
                         "r1": args[6], "r2": args[7]},
)
print(result.return_value)   # 所有字段经两侧隐藏指针缓冲区完整回程

# 变参：窄整数提升 i32、f32 提升 f64，南端变参整组走栈并写 RSA 快照
vsig = Signature([Param(i32, False), Param(f32, True)], variadic=True)
vresult = Bridge(north_abi(), south_abi()).round_trip(vsig, [10, 2.5])
assert vresult.target_frame.rsa_matches_regs()  # RSA 与寄存器快照一致
```

## 运行方法

要求 Python 3.11（开发与验证版本为 3.11.6），仅用标准库：

```bash
python3 -m unittest discover -s tests -v
```

隔离模式（忽略站点包、环境变量，验证无隐式依赖）：

```bash
python3 -I -c "import sys; sys.path.insert(0,'.'); \
import unittest; r=unittest.TextTestRunner().run( \
unittest.defaultTestLoader.discover('tests')); \
sys.exit(0 if r.wasSuccessful() else 1)"
```

## 验证范围（均由实际执行的断言覆盖，75 个用例）

- **布局与对齐**：字段偏移、首尾填充、嵌套结构、定长数组、叶子枚举
- **序列化**：有/无符号整数全边界值、f32/f64 位模式、大小端字节序差异、
  越界拒绝、形状检查
- **填充语义**：填充字节序列化为 0；污染填充后逻辑值仍相等（`mask_padding`
  /`equal_values`）；与填充相邻的具名字段不被误伤
- **分块规则**：HFA 每浮点叶子占连续浮点槽；超 `hfa_max` 退化为切块；
  混合块归整数组；整数数组切块
- **落位策略**：北端整组落栈（HFA、混合结构两组场景）、南端逐块拆分且
  HFA 要求连续槽、整数/浮点游标独立推进
- **隐藏返回指针**：大返回值阈值判定；sret 先占整数槽导致的
  “只差一槽”签名；窄 ABI 下 sret 占满唯一槽、实参全部落栈；两端 sret
  缓冲区独立、字节序不同但逻辑值一致
- **变参**：i8/i16→i32、f32→f64 提升与解码收缩（含超范围收缩报错）、
  北端变参走寄存器、南端变参整组走栈、RSA 与寄存器逐字节一致的快照校验
- **端到端往返**：南北/北南两个方向、标量/数组/HFA/混合/嵌套结构、
  Void 返回、小结构在一端走寄存器而另一端走 sret 的回程重分类
- **题面点名场景**：`TestOneSlotShortWithSret` 用寄存器只差一槽与隐藏
  返回地址同时出现的签名，逐字段往返核对全部实参与返回值
- **补充边界**：零大小数组成员、栈块填充污染后字段无损、深嵌套结构往返、
  布尔标量误传拒绝、非法寄存器分组/越界槽访问报错

## 设计边界（合成规则，非真实 ABI 复刻）

- 寄存器槽宽固定 8 字节，块数据置于槽首、余字节清零；栈块按 8 字节对齐
- 不模拟调用指令、CPU 状态或真实系统栈生长方向，地址是合成 `Memory`
  内的非负整数
- 聚合类型不做变参默认提升；空结构体不支持；指针仅以合成 sret 句柄形式出现
