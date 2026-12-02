# 企业内网口令双向认证模块（SRP-6a 风格）

纯 Python 3.11 标准库实现（仅用 `hashlib` / `secrets` / `time`），无第三方依赖。
客户端与服务端在登录期间相互确认身份，服务端只保存验证元，不保存口令。

## 参数与编码约定（题面样例）

- 素数 `N`：RFC 2409 第 2 群（1024-bit MODP）素数；生成元 `g = 2`；乘数 `k = 3`。
- 编码：所有字段按 **4 字节大端长度前缀 + 原始字节** 级联后做 SHA-256；
  大整数（A、B、S）先按 `N` 的字节宽度做固定长度大端编码再参与长度前缀编码。
- `x = SHA256(enc(账号, 盐, 口令))`（整数解释），验证元 `v = g^x mod N`。
- `u = SHA256(enc(账号, 盐, 会话编号, A, B))`，绑定完整转录。
- 共享材料：客户端 `(B − k·g^x)^(a+ux) mod N`，服务端 `(A·v^u)^b mod N`，两者相等。
- 确认值按方向区分：`M1 = H("C2S", sid, A, B, K)`（客户端证明），
  `M2 = H("S2C", sid, A, B, K)`（服务端证明），`K = SHA256(enc(S))`。
- 登录回执 `receipt = "receipt:" + H("receipt", sid, K)`，仅在会话确认成功后签发。

## 公开 API（`srp.py`）

### 常量与工具
- `N, G, K, N_BYTES`：样例群参数。
- `AuthError`：所有认证拒绝情况统一抛出的异常。
- `encode_fields(*fields)` / `pad_int(v)`：编码约定原语。
- `compute_x(account, salt, password)` / `compute_u(account, salt, session_id, A, B)`。
- `derive_key(S)` / `confirmation_value(direction, sid, A, B, key)` / `issue_receipt(sid, key)`。

### 服务端 `SrpServer(n=N, g=G, k=K, timeout=30.0, clock=time.monotonic)`
- `register(account, password, salt=None) -> bytes`：注册，只保存账号、盐、`v`，返回盐。
- `begin(account, A, session_id=None) -> (salt, session_id, B)`：登录应答。
  拒绝未知账号、零模公值 `A % N == 0`、会话编号冲突、零扰动值 `u == 0`。
- `confirm(session_id, M1) -> (M2, receipt)`：登录确认。校验通过才签发回执；
  拒绝未知/超时会话与确认值不符；**已完成的同一确认重投幂等返回原 `(M2, receipt)`**。

### 客户端 `SrpClient(account, password, n=N, g=G, k=K)`
- `start() -> (handle, A)`：发起握手，发送账号与 `A = g^a mod N`。
- `respond(handle, salt, session_id, B) -> M1`：处理服务端应答，返回客户端确认值。
  拒绝零模公值 `B % N == 0`、零扰动值 `u == 0`。
- `finalize(handle, M2, receipt) -> receipt`：校验服务端确认值与回执，通过则接受。

同一客户端可持有多个并发握手（按 `handle` 区分），同一账号可同时走多次握手。

## 运行方法

```bash
cd <本目录>
python3 -m unittest discover -s tests -v
```

最小使用示例：

```python
from srp import SrpServer, SrpClient

server = SrpServer()
server.register("alice", "s3cret")

client = SrpClient("alice", "s3cret")
handle, A = client.start()
salt, sid, B = server.begin("alice", A)
m1 = client.respond(handle, salt, sid, B)
m2, receipt = server.confirm(sid, m1)   # 确认成功才签发回执
assert client.finalize(handle, m2, receipt) == receipt
```

## 验证范围（tests/test_srp.py，共 17 例，全部实测通过）

- **正常场景**：完整握手签发并校验回执；服务端只保存盐与验证元（不出现口令）；
  确认值方向区分（M1 不能冒充 M2）。
- **拒绝场景**：错误口令、未知账号、未知会话、篡改确认值、重复会话编号。
- **边界（题面要求）**：零模公值 `A ∈ {0, 2N}` 服务端拒绝；零模公值 `B ∈ {0, N}`
  客户端拒绝；零扰动值 `u == 0` 双端拒绝（以 mock 使转录摘要退化为 0 验证判断逻辑）；
  超时会话拒绝（注入假时钟越过超时窗口，且超时后会话被清除）。
- **交错与重投（题面要求）**：同一账号两次并发握手、确认消息交错到达，
  各自得到正确且互不相同的回执；跨会话确认被拒绝；
  重投已完成的同一确认幂等返回原 M2 与原回执，不符的确认值仍被拒绝。

## 安全说明

本模块只实现题面规定的防御性判断（零模公值、零扰动值、超时、确认值校验、
重投幂等），不包含也不生成任何攻击或规避载荷。样例 1024-bit 群仅作题面演示，
生产使用应替换为 3072-bit 以上安全素数群并配合传输层保护。
