# 灰度 DCT 照片打码发布器

档案室要公开打码的灰度照片，但对外只发**量化余弦系数包**，接收方自行解码。
本项目实现发布器：输入按 8×8 分块的量化 DCT 系数、量化表、四分之一圈旋转、
整数裁框和公开版遮盖区域，输出按源块顺序装包并附带显示变换的确定性字节包。

仅依赖 Python 3.11 标准库（`math`、`struct`、`dataclasses`、`json`、`argparse`），
无第三方依赖，不需要安装任何包。

## 处理规则（题面映射）

1. **正逆变换**：8×8 正交（归一化）DCT-II / DCT-III，矩阵满足 `M·Mᵀ = I`。
2. **像素还原**：量化系数先逆量化（乘步长），再 IDCT，结果取最近整数，
   半整数向远离零方向舍入，并限幅到 `[0, 255]`。
3. **量化规则**：`q = round_half_away(coeff / step)`，半整数向远离零方向舍入；
   重编码使用与输入完全相同的量化表和规则。
4. **块处置**（按源块顺序逐块判定）：
   - 完全可见且未碰遮盖：**原样保留**输入量化系数（标志位 `kept`）。
   - 碰到裁框边缘或遮盖：先还原到像素格，把所有不可公开格置成指定灰度，
     再按同一量化规则重新编码（标志位 `reencoded`）。
   - 整块不可见（裁框外或被遮盖全覆盖）：**省略**，不进入封包。
5. **显示变换**：顺时针四分之一圈旋转（0/1/2/3）+ 整数半开裁框
   `[x0,x1)×[y0,y1)`，遮盖矩形定义在裁框后的公开版坐标系。
6. **确定性**：所有多字节整数使用网络字节序（大端）、固定字段顺序、无对齐填充。
   两份输入只要获准解码像素相同、原样保留块相同，外发包逐字节相同
   （含边缘重编码块与目录）。

## 目录结构

```
dct_redactor/
  dct.py        正交 DCT-II / IDCT（DCT-III），8×8 正交矩阵
  quant.py      半整数远离零舍入、量化/逆量化、像素取整限幅
  geometry.py   旋转坐标映射、CropRect/MaskRect/ReleaseRequest 数据类型
  coding.py     块解码、块重编码管线、块分类（omitted/kept/reencoded）
  package.py    二进制封包格式、严格解析器、接收方 render_public 渲染
  publisher.py  发布主入口 publish/build_package、输入校验、像素便捷编码
  cli.py        命令行：JSON 请求 -> 封包；封包 -> 目录摘要
tests/          43 个 unittest 用例与合成数据构造工具
```

## 公开 API

### 核心类型（`dct_redactor.geometry`）

- `CropRect(x0, y0, x1, y1)`：旋转后显示画布上的整数半开裁框。
- `MaskRect(x0, y0, x1, y1)`：公开版上的整数半开遮盖矩形。
- `ReleaseRequest(coeff_grids, quant_table, rotation, crop, masks, gray, blocks_per_row)`：
  - `coeff_grids`：按源块顺序（块行优先）的 8×8 量化系数嵌套整数元组。
  - `quant_table`：长度 64 的正整数量化步长（自然顺序 `u*8+v`，取值 1..255）。
  - `rotation`：顺时针四分之一圈次数，0/1/2/3。
  - `gray`：不可公开格统一灰度，0..255。
  - `blocks_per_row`：源图每行的 8×8 块数（源宽 = 该值 × 8）。

### 发布（`dct_redactor.publisher`）

- `publish(req: ReleaseRequest) -> bytes`：发布主入口，返回外发字节包。
- `build_package(req) -> Package`：同逻辑但返回未序列化的 `Package` 对象。
- `pixels_to_coeffs(pixels, quant_table) -> tuple`：把整幅灰度像素图按 8×8
  分块编码为量化系数，便于从像素构造输入或测试。

### 接收方（`dct_redactor.package`）

- `parse_package(data: bytes) -> Package`：严格解析，任何结构错误抛 `ValueError`。
- `render_public(pkg: Package) -> list[list[int]]`：按包内旋转/裁框/遮盖还原
  公开版灰度图；被省略块对应的公开格填包内 `gray`。
- `Package` 字段：`source_width/source_height`、`rotation`、`crop`、`masks`、
  `gray`、`quant_table`、`entries`；`BlockEntry` 含 `source_index`、`kept`、`coeffs`。

### 命令行

```bash
# 从 JSON 请求发布封包
python3 -m dct_redactor.cli publish request.json out.pkg
# 查看封包目录与显示变换摘要
python3 -m dct_redactor.cli inspect out.pkg
```

请求 JSON 字段与 `ReleaseRequest` 对应（`width`/`height` 为源图像素尺寸，
必须是 8 的倍数）。隔离环境可用 `python3 -I dct_redactor/cli.py ...` 直接运行。

## 封包字节格式（版本 1，大端、无填充）

| 偏移 | 字段 |
| --- | --- |
| 0 | magic `DCTPKG1`（7 字节） |
| 7 | u16 源宽、u16 源高（像素，8 的倍数） |
| 11 | u8 rotation（0..3） |
| 12 | i32 × 4 裁框 `x0,y0,x1,y1` |
| 28 | u32 mask_count |
| 32 | u8 gray |
| 33 | mask 记录 × N：i32 × 4（每条 16 字节） |
| 之后 | u8 量化表 × 64 |
| 之后 | u32 block_count |
| 之后 | 目录 × N：u32 source_index + u8 flags（bit0=保留，bit1=重编码），按源块索引严格递增 |
| 之后 | 块数据 × N：int16 系数 × 64（8×8 自然顺序） |

## 运行测试

任务指定命令（在工作区根目录执行）：

```bash
python3 -m unittest discover -s tests -v
```

隔离模式同样支持（测试模块自带 `sys.path` 引导，库代码本身不依赖该引导）：

```bash
python3 -I -m unittest discover -s tests -v
```

当前结果：**43 个用例全部通过**。

## 验证范围

全部使用本地确定性合成数据（固定随机种子的梯度灰度图），覆盖：

- **变换正确性**：DCT 矩阵正交性（误差 < 1e-14）、常量块 DC 系数、
  IDCT 重建误差、非 8×8 输入拒绝。
- **舍入规则**：正负半整数远离零、非半整数取最近、量化半整数（±1.5 步长）、
  像素限幅到 0/255。
- **几何**：四种旋转的源↔显示坐标双射、旋转后画布尺寸、半开矩形边界、
  裁框/遮盖越界与空矩形校验。
- **发布规则**：
  - 全帧无遮盖时所有块原样保留、系数逐字节不变；
  - 块内遮盖只重编码受影响块，其余块保留；
  - 遮盖跨块边界、遮盖与块边界精确对齐、整块遮盖时省略；
  - 裁框尺寸非 8 倍数时的边缘块重编码、整列/整行块省略；
  - 四种旋转分别叠加裁框与遮盖的渲染对照；
  - 灰度极值 0/1/128/254/255。
- **字节等价性（题面核心）**：构造两份不同输入，差异只藏在重编码块的
  非公开格且获准公开像素相同、原样保留块相同，断言外发包**逐字节相同**；
  反向用例证明公开像素不同则封包必然不同；重复发布确定性。
- **封包健壮性**：magic/截断/尾部多余字节/非法 rotation/非法目录标志位/
  非正量化步长/乱序目录均被 `parse_package` 拒绝。
- **输入校验**：块尺寸、量化表长度与范围、系数 int16 范围、rotation、gray、
  裁框与遮盖越界、旋转后画布尺寸不匹配、空发布。
- **CLI**：JSON→封包→inspect 全链路，以及 `python3 -I` 子进程隔离运行。

## 设计说明与已知边界

- 源图宽高要求为 8 的倍数（题面给定按 8×8 分块输入）；不支持部分块。
- 量化步长限定 1..255（封包用 u8 存表），量化系数限定 int16；
  重编码若溢出 int16 会抛 `OverflowError`（常规 0..255 像素与步长 ≥1 下不会触发）。
- 接收方对被省略块的公开格统一填包内 `gray`：这些格子本就属于不可公开区域，
  填充值不构成信息泄露，且让接收方总能渲染出完整矩形公开版。
- 字节等价性依赖 IEEE-754 double 的确定性 DCT 运算；测试中的等效输入构造
  采用粗量化表并带重试，显式校验公开格二次量化后不漂移。
