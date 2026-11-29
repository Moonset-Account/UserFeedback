# isolation_check — 静态设备内存隔离检查

一个纯 Python 3.11 库（无第三方依赖），对**平台配置声明**做静态隔离检查：不接触任何设备、不建立映射、不访问网络，只根据声明的物理窗口推导页级后果。

题目要求的两类描述粒度都支持：同一块物理内存可以被粗粒度（一个大窗口）和细粒度（多个局部窗口）分别描述，也可以经两个不同的翻译偏移以两个设备地址窗口出现——它们都指向同一个物理页，因此只有**一个**页身份。

## 结论速览

- 输入：设备声明的半开物理窗口、页大小、翻译偏移、每页所有者、明确允许的只读共享。
- 窗口按**整页向外扩张**核对读写权限（`start` 下取整、`end` 上取整）。
- 窗口边缘跨入相邻所有者的页（包括只多出 1 字节）会被报告为 `WINDOW_EDGE_INTO_FOREIGN_PAGE`。
- 两个只读共享声明**只有**在帧身份（物理范围）与分享用途都相同时才合并；否则不合并并报告原因。
- 输出：每个窗口的实际覆盖、每页实际产生 / 被允许 / 超出的权限（总量与按设备）、以及冲突清单。
- 支持撤回复核：`revoke_window` 给出撤回前后的逐页对比，覆盖"同一页先被三份局部窗口覆盖、再为其中一份撤回许可"的情形。

## 运行方法

```bash
# 测试（题面指定命令）
python3 -m unittest discover -s tests -v

# 命令行：文本报告；有 error 时退出码 1，无冲突为 0，输入错误为 2
python3 -m isolation_check examples/platform_conflict.json

# JSON 报告
python3 -m isolation_check examples/platform_conflict.json --json

# 撤回复核：撤回 isp 的全部页 / 仅撤回第 2 页
python3 -m isolation_check examples/platform_conflict.json --revoke isp
python3 -m isolation_check examples/platform_conflict.json --revoke isp --pages 2
```

## 公开 API

从包根导入：

```python
import isolation_check as ic
```

### 模型（`isolation_check.model`）

| 名称 | 说明 |
| --- | --- |
| `DeviceWindow(name, device, start, end, read=True, write=False, translate=0)` | 一个设备的半开物理窗口。`translate` 仅决定设备看到的地址（`device = physical + translate`），不改变页选择。窗口必须非空、地址非负；`write=True` 必须同时 `read=True`。 |
| `PageOwner(start, end, owner)` | 每页所有者，必须按页大小对齐且整页。 |
| `SharedDeclaration(device, frame_start, frame_end, purpose, read_only=True)` | 一个设备对某帧某用途的只读共享声明；`read_only=False` 会被拒绝。 |
| `PlatformConfig(page_size, windows, page_owners, shared_declarations)` | 完整配置。`page_size` 必须是 2 的幂。提供 `from_dict` / `to_dict` / `from_json_file`。 |
| `IsolationInputError` | 所有输入/声明错误（`ValueError` 子类）。 |

辅助：`format_flags`、`parse_flags`、`flags_of`、`page_identity`、`frame_identity`。

### 分析

| 名称 | 说明 |
| --- | --- |
| `check_platform(config, revocations=None)` | 返回 `CheckReport`。 |
| `revoke_window(config, window_name, pages=None)` | 撤回某窗口（全部页或指定页）并返回撤回前后的 `RevocationResult`。 |
| `expanded_page_range(window, page_size)` | 窗口向外扩张后的对齐区间。 |
| `mapped_page_indexes(window, page_size)` | 窗口实际映射的页序号列表。 |

### 结果

`CheckReport`：`pages`、`windows`、`shares`、`findings`、`errors`、`warnings`、`is_isolated`、`page(i)`、`page_by_address(addr)`、`page_by_hash(h)`、`codes()`、`findings_with(code)`、`to_dict()`、`render_text()`。

`PageRecord`：`index`、`start`、`end`、`hash`、`owner`、`mappings`、`effective_flags`（该页实际产生权限的并集）、`allowed_flags`（按所有者/共享规则允许的并集）、`excess_flags`（按设备汇总的越权位）、`device_permissions`（逐设备明细）、`shared_devices`、`revoked_windows`、`undeclared_bytes`、`permission_for(device)`、`readable`、`writable`。

`DevicePagePermission`：`device`、`effective_flags`、`allowed_flags`、`excess_flags`、`is_owner`、`is_shared`、`windows`、`is_unauthorised`。

`RevocationResult`：`window`、`revoked_pages`、`affected_page_indexes`、`page_changes`、`before`、`after`、`resolved_findings`、`remaining_findings`、`new_findings`、`fully_unmapped_pages`、`still_writable_pages`、`lost_write_pages`、`is_isolated_after`。

`PageChange`：撤回前后该页的 `before/after_effective_flags`、`lost_flags`、`gained_flags`、`became_unmapped`，以及被撤回窗口自身的 `revoked_window_before/after/lost_flags`（用于区分"页整体仍可写"与"该窗口确实失去写权限"）。

### 关键语义

- **页身份**：`page_identity(page_start, page_size)`，只由对齐物理地址与页大小决定。不同 `translate` 的窗口看到同一物理页时，身份相同。
- **帧身份**：`frame_identity(frame_start, frame_end, page_size)`。共享合并要求帧身份与 `purpose` 都相同。
- **权限判定按设备分别进行**：某设备的写权限不会因为同页上所有者也在写而被"抵消"；`excess_flags` 是该设备自身声明与其自身授权之差。
- **共享只授读**：合并成功的共享给参与者授予读权限；任何参与者窗口声明写，会被报 `SHARE_DEVICE_WRITABLE`，且其写仍计入越权。
- **撤回只影响被点名窗口**：其他窗口的授权保留；因此三份局部窗口覆盖同页、撤回其中一份时，页整体仍可写，但被撤回窗口自身变为 `-`。

## Finding 代码

| 代码 | 严重级 | 含义 |
| --- | --- | --- |
| `WINDOW_EDGE_INTO_FOREIGN_PAGE` | error | 窗口边缘经整页扩张跨入相邻所有者的页（覆盖不足整页） |
| `WINDOW_FOREIGN_PAGE` | error | 窗口完整映射了别人的页且无共享 |
| `WINDOW_CROSSES_OWNER` | error | 窗口跨越多个所有者 |
| `WINDOW_MAPS_UNOWNED_PAGE` / `PAGE_UNOWNED` | error | 映射了无所有者的页 |
| `WINDOW_EDGE_ROUNDS_OUT` | warning | 窗口只覆盖自己页的一部分，对齐会扩到整页 |
| `PAGE_FOREIGN_ACCESS` | error | 某设备对该页产生越权访问 |
| `PAGE_FOREIGN_WRITE` | error | 非所有者且无读写授权却可写 |
| `PAGE_UNMAPPED_AFTER_REVOCATION` | warning | 撤回后该页不再被任何窗口映射 |
| `PAGE_MULTI_WINDOW` | info | 同一页经多个窗口到达 |
| `SHARE_UNMERGEABLE` | error | 同帧同用途的声明不足两份，不发放读授权 |
| `SHARE_PURPOSE_MISMATCH` | error | 同一设备对同一帧声明了多个用途 |
| `SHARE_FRAME_MISMATCH` | warning | 同用途下帧范围重叠但身份不同，不合并 |
| `SHARE_UNOWNED_FRAME` / `SHARE_CROSS_OWNER_FRAME` | error | 共享帧含无主页 / 跨所有者 |
| `SHARE_DEVICE_NOT_MAPPED` | error | 声明共享的设备没有活动窗口覆盖整个帧 |
| `SHARE_DEVICE_WRITABLE` | error | 非所有者设备声明只读共享却申请写 |
| `SHARE_UNKNOWN_DEVICE` / `SHARE_UNALIGNED_FRAME` | error | 未知设备 / 帧未按页对齐 |
| `WINDOW_DUPLICATE_NAME` | error | 窗口重名 |

## 验证范围（本地合成数据）

`python3 -m unittest discover -s tests -v` 覆盖 108 个用例，分 7 个文件：

- `test_model.py`：对齐取整规则（含 1 字节越界）、页/帧身份稳定性与翻译无关、标志格式化、各类非法输入（空/倒置/负地址/只写/对齐/重复所有者/非 2 的幂页大小/非只读共享）。
- `test_checker.py`：窗口覆盖、翻译不改覆盖、同页多窗口合并、只读/读写页权限、边缘扩张跨入相邻所有者（双向）、无主页、错误/警告分区。
- `test_sharing.py`：同帧同用途合并、不同用途不合并、同用途不同帧不合并、单声明不可合并、单设备重复声明、三方合并、共享者写、共享者未映射/部分未映射、无主/跨所有者帧、未对齐帧、未知设备、重叠帧（warning）、共享只授读、帧身份按物理地址、单设备细粒度多窗口合并。
- `test_revocation.py`：三份局部窗口覆盖同页后撤回一份（页仍可写但被撤窗口为 `-`）、三份中撤掉唯一写者降为只读、撤回唯一窗口变未映射、按页局部撤回、越界/负页序号拒绝、撤回解决冲突、共享读端撤回、部分撤回使整帧共享失效。
- `test_scenarios.py`：不同粒度描述同一内存、同一物理页经两个地址窗口、跨设备别名（有/无共享）、混合平台冲突与共享共存、finding 排序与去重。
- `test_report.py`：逐设备权限视图、`to_dict` JSON 可序列化、配置 dict/JSON 往返、非法 JSON / 缺键、文本渲染。
- `test_cli.py`：示例配置加载与冲突、退出码 0/1/2、`--json`、`--revoke`（全部页与指定页）、`python3 -m` 入口。

所有断言均来自本机实际执行；未使用任何真实设备、真实内存或网络目标。

## 目录

```
isolation_check/
  __init__.py      公开导出
  __main__.py      命令行入口
  model.py         声明模型与校验
  checker.py       对齐、覆盖、权限推导、冲突与撤回分析
examples/
  platform_conflict.json   合成冲突示例
tests/              unittest 套件
```
