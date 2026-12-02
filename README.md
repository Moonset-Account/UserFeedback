# 有序 Merkle 树范围查询：出证与复核模块

外包档案库只把**每版有序树的根摘要**留在本单位。本包提供一对模块，让审计员
仅凭已封存根就能核对范围查询是否返回了**全部命中**，并支持可验证分页与翻页间
发布新根的场景。仅使用 Python 3.11 标准库（`hashlib`、`hmac`、`dataclasses`），
无任何第三方依赖。

## 1. 数据模型与承诺结构

### 复合键与排序

* 叶子以 `CompositeKey(business_key, row_number)` 全局唯一标识，按
  “业务键 UTF-8 字典序 → 稳定行号”升序排列；同一业务键的多行因此有确定全序。
* 每个节点承诺三件事：自身覆盖范围（最小/最大复合键）、叶数、有序子摘要。
* 空树使用独立域标签的固定根 `EMPTY_ROOT`。

### 字节编码的字段边界区分（`merkle_range/encoding.py`）

* 每个哈希前映像带域分离标签：`MRv1-leaf`、`MRv1-node`、`MRv1-empty`、
  `MRv1-continuation-token`、`MRv1-root-seal`，不同类型前映像不可能碰撞。
* 变长字段统一 `u32 长度 || 字节` 成帧；整数使用大端定宽（`u32/u64`）。
  例如 `("ab","c")` 与 `("a","bc")` 的编码不同，杜绝字段粘连歧义。
* 行正文使用递归确定性规范编码（字典键排序、值带类型标签），
  拒绝 NaN/Infinity 等不稳定表示。

### 摘要层级

* 行承诺（leaf digest）：`SHA256(TAG_LEAF || 复合键 || 规范正文)`。
* 叶子节点摘要：`SHA256(TAG_LEAF || 复合键 || 行承诺)`，节点摘要不含正文。
* 内部节点摘要：
  `SHA256(TAG_NODE || 最小键 || 最大键 || 叶数 || 左摘要帧 || 右摘要帧)`。
  子摘要按左到右固定顺序承诺，交换子节点会改变根。

## 2. 范围证明与折叠规则（`library.py` / `proof.py` / `verifier.py`）

出证方对树做剪枝遍历，证明是一棵四种节点组成的剪枝树：

| 证明节点 | 含义 | 是否含行正文 |
| --- | --- | --- |
| `InRangeLeaf` | 切片内命中叶子 | 含完整规范正文 + 行承诺 |
| `OutOfRangeLeaf` | 边界上被展开的范围外叶子 | **仅键 + 行承诺，无正文** |
| `FoldedNode` | 与切片不相交的整棵子树 | **仅节点头（范围/叶数/两个子摘要）** |
| `InternalProof` | 碰到边界而展开的内部节点 | 不含正文，只含节点头与子证明 |

规则：

* 子树承诺范围与本页切片**不相交** → 整棵折叠，只发哈希认证过的节点头；
* 碰到切片边界的子树 → 递归展开到叶子，用范围外叶子排除遗漏；
* 证明覆盖整个切片，页面命中行是证明中区间内叶子的**严格前缀**。

复核方执行的检查（全部失败即抛 `VerificationError`）：

1. **根认证**：证明重算根必须等于封存根，且该版本根已在本单位登记册封存。
2. **节点头自洽**：内部节点范围、叶数等于左右汇总；有序子摘要必须与
   重算的子节点摘要逐一相等。
3. **叶数闭合**：所有叶子与折叠子树的叶数之和等于根承诺叶数，
   整棵树都被遍历，无法静默丢弃子树。
4. **折叠不相交**：折叠子树承诺范围与切片相交即拒绝（防“谎报折叠藏行”）。
5. **边界覆盖**：切片下界之外、末页上界之外必须由折叠子树/范围外叶子覆盖；
   若整树端点（由根认证的 `tree_min/tree_max`）已不越过边界，则证明
   “边界之外在树中根本不存在行”。开区间端点相等时正确判为范围外。
6. **行一致**：页面行与证明区间内叶子同键、同序、同行承诺，严格递增且在切片内。
7. **隐私**：范围外叶子与折叠节点在结构和线格式层面均无正文字段；
   测试直接断言范围外行的秘密字符串不出现在页面字节中。

## 3. 分页与续读凭据（`token.py`）

* 续读凭据 `ContinuationToken` 绑定：上一页最后一个复合键、上一版版本根、
  原始查询范围、页序号，附 HMAC-SHA256（出证/复核共享 ≥16 字节 MAC 密钥）。
* 下一页切片下界 = 上一页末键的**开区间**（严格大于），证明本页从紧随它的
  第一条开始；篡改任一字段都会导致 MAC 校验失败（`TokenError`）。
* 命中数超过页大小才签发凭据；终页（含空结果页、空树）不签发。
* **翻页间发布新根**：每页携带自己的版本号与根，分别独立复核；
  未在本单位封存的版本根一律拒绝。整段拼接逐页校验续读链（末键、范围、
  页序号连续、无重叠无缺口），允许相邻页版本不同。

## 4. 公开 API

```python
from merkle_range import (
    # 数据模型
    Row, CompositeKey, KeyRange,
    # 封存根（审计员信任根）
    RootRegistry, RootSeal, EMPTY_ROOT,
    # 出证方
    ArchiveLibrary,
    # 复核方
    Verifier, VerifiedPage,
    # 凭据与线格式
    ContinuationToken, Page, Slice,
    # 异常
    MerkleRangeError, VerificationError, TokenError, UnknownVersionError,
)
```

典型流程：

```python
mac_key = b"shared-secret-at-least-16-bytes"
library = ArchiveLibrary(mac_key)
seal = library.publish(version=1, rows=rows, issued_at="2026-12-03T00:00:00Z")

registry = RootRegistry()                       # 本单位持有
registry.seal(seal.version, seal.root, seal.issued_at)
verifier = Verifier(registry, mac_key)

query = KeyRange(lower=CompositeKey("a", 1), upper=CompositeKey("m", 9))
page = library.first_page(version=1, query=query, page_size=50)
verifier.verify_page(page)                      # 单页独立复核

pages = [page]
while pages[-1].continuation is not None:
    pages.append(library.next_page(
        version=1, query=query, page_size=50,
        token=pages[-1].continuation,
    ))
all_rows = verifier.stitch(pages)               # 整段无缺口拼接

wire_bytes = page.to_wire(mac_key)              # 确定性线格式
restored = Page.from_wire(wire_bytes, mac_key)  # 严格解析，截断即拒绝
```

辅助构造：`build_tree(rows)`、`root_digest(root)` 可脱离档案库直接建树取根。

## 5. 运行方法

```bash
python3 -m unittest discover -s tests -v
```

要求 Python 3.11（开发验证版本 3.11.6），无需安装任何依赖、无需联网。

## 6. 验证范围（tests/，共 63 个用例）

* `test_encoding.py`：大端定宽整数、长度帧防字段粘连、线格式截断拒绝、
  规范编码确定性与类型区分、叶子/内部节点域分离、子节点顺序敏感性。
* `test_tree.py`：空树固定根、重复复合键拒绝、同业务键多行、排序确定性、
  改任一行根即变、封存登记册的封存/查重/形状校验。
* `test_range.py`：
  * 正常场景：全表单页、有界区间精确命中、单侧无界、每页独立可验；
  * 折叠与展开：不相交子树折叠计数、叶数闭合覆盖整树、开区间边界展开为
    无正文的范围外叶子；
  * **空区间**：同键双侧开区间、上界高于全部键、空库查询；
  * **同业务键横跨三页**：7 行同键、页大小 3，逐页与整段拼接验证；
  * 隐私：范围外行的秘密字节不出现于页面线格式；
  * 抗篡改：未封存根、根摘要不符、正文伪造、丢行、折叠谎报相交、
    整树端点伪造、线格式截断、错误 MAC 密钥。
* `test_pagination.py`：本页首行紧随上页末键、凭据四要素绑定、
  凭据篡改/错钥检测、错误查询范围拼接拒绝、重放页面拒绝、页序号跳跃拒绝、
  无缺口全量拼接、**翻页间发布新根**（每页独立验证、跨根拼接、未封存根拒绝）、
  页面与凭据的线格式往返。
* `test_attacks.py`：藏行专项攻击——折叠覆盖命中行、整子树缺失、
  伪造子摘要、命中叶子误标范围外、折叠叶数注水、贪婪闭区间制造重复行、
  抽掉中间页、页面行非证明叶子前缀、叶子/内部摘要域区分。
* `test_randomized.py`：60 组随机合成数据（随机树规模 0–40、随机开闭区间、
  随机页大小、同业务键簇），断言出证必过复核，且拼接结果与对原始行的
  朴素区间过滤完全一致；所有页面均经过线格式往返。

## 7. 安全边界与设计说明

* 信任根只有本单位 `RootRegistry` 中的封存摘要；档案库返回的明文、证明、
  凭据全部不可信，均通过哈希/HMAC 重新核算。
* 范围外数据只暴露不透明摘要与节点头，证明中不出现范围外行的正文字段。
* 本模块只实现题面规定的防御性判断（完整性、范围绑定、隐私、凭据鉴别），
  不含任何利用、入侵或规避逻辑。
* 证明大小与“切片命中数 + 树高”同阶；分页只截断返回行，证明仍覆盖完整切片，
  以保证单页可独立验证完整性。
