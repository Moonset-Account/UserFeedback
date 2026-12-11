# 轮换窗口 · 双钥便笺核验（本地前端演示）

题目原样：同一浏览器页在轮换窗口收到两机构的签名便笺，**机构、版次、消息编号重合，仅签名钥指纹不同**。

读者端行为：

- 只按便笺里**实际出现过的指纹**下载对应的公开验证资料；
- 内部发签资料（私钥）只存在于 `fixtures/internal/`，任何网络响应都拿不到；
- 新钥公开资料比旧钥先到时，两窗仍各自接纳自己那份真实便笺；
- 旧签名配改文，即使机构/版次/编号一致也拒绝；
- 并发 37 份含重复便笺的冷访问，两个公开证书包各 2 KiB，证书正文合计最多 4 KiB。

## 运行

```sh
# 需要 Node.js ≥ 20（用到 WebCrypto、fetch、node:test）
npm run fixtures      # 生成随题合成样例（两把新 P-256 钥 + 三份便笺 + 两份公开资料）
npm run serve         # 本地静态服务，默认 http://127.0.0.1:8787/
```

浏览器打开 **http://127.0.0.1:8787/** 即入口。页面默认核验“随题样例”：
窗口 A 显示机构甲（轮出钥）的便笺，窗口 B 显示机构乙（轮入钥）的便笺；
页面底部“网络审计”逐条列出实际下载的公开验证资料与证书正文字节数。

切换到“冷访问 37 份（含重复便笺）”再点“开始核验”，可复现并发冷访问场景。

服务只监听 `127.0.0.1`，只读 `public/` 白名单内的文件，附带 CSP、`no-store`、`nosniff` 等响应头。

## 测试

```sh
npm test
```

按文件说明其覆盖：

| 文件 | 覆盖 |
| --- | --- |
| `tests/verify.test.mjs` | 两机构合法签名均接纳；旧签名配改文拒绝；指纹错配、公钥被替换、未知字段混入全部拒绝；编号/正文/版次/指纹任一变化都改变签名载荷 |
| `tests/registry.test.mjs` | 只请求便笺中出现的指纹；重复便笺只下载一次；37 份冷访问去重为 2 次下载、合计 4096 字节；下载不符/失败/私钥字段混入均拒绝 |
| `tests/ordering.test.mjs` | 新钥资料先到、旧钥资料迟到时两窗均接纳；42 份并发结果不串钥；迟到包不改写已归位结果 |
| `tests/server.test.mjs` | 路径穿越与编码变体全部 404；内部材料与 `package.json`/`tools/` 不可获取；只允许 GET/HEAD；CSP 无 `unsafe-inline`/`unsafe-eval` |
| `tests/smoke.test.mjs` | 真实启动服务与 `tools/serve.mjs` 入口脚本，核对资源可获取、内部材料不可获取 |
| `tests/browser.test.mjs` | 真实无头 Chrome 端到端：两窗接纳、改文拒绝、网络层只出现两个公开资料、审计合计 4096 字节；37 份冷访问；网络层延迟旧钥资料使新钥先到 |

`tests/browser.test.mjs` 需要本机 `/Applications/Google Chrome.app`；缺失时该文件的三个用例自动跳过（其余测试不依赖浏览器）。

## 样例与边界值

`npm run fixtures` 生成（已随仓库提交）：

- `public/data/notes.json`：三份便笺
  - `note-outgoing`：机构甲轮出钥签署，合法
  - `note-incoming`：机构乙轮入钥签署，合法
  - `note-tampered`：沿用 `note-outgoing` 的签名，**正文只改一个字**（“消息”→“讯息”），机构/版次/编号/指纹全同 → 必须拒绝
- `public/pub/joint-editorial/<指纹>.json`：两份公开验证资料，`certificate` 各 **2048 字节**
- `fixtures/internal/signing-material.json`：私钥，**不在 `public/` 下**，服务端白名单不暴露

规范化签名载荷（`public/app/canonical.js`）：键排序的紧凑 JSON，字段为
`v, institution, edition, messageNo, body, keyFingerprint`；签名算法 ECDSA P-256 + SHA-256，
签名编码为 64 字节原始 `r||s`（base64url），指纹为 `SHA-256(未压缩公钥点)` 前 16 字节（base64url）。

## 目录

```
public/                 可发布的读者端（唯一静态根）
  index.html
  app/canonical.js      规范化载荷
  app/verify.js         便笺/资料结构白名单 + 签名核验
  app/registry.js       按指纹按需下载、去重、字节核算
  app/main.js           两窗渲染 + 网络审计
  data/                 随题样例（manifest、notes）
  pub/<机构>/<指纹>.json 公开验证资料
fixtures/internal/      内部发签资料（不发布）
tools/                  本地服务、白名单、样例生成、CDP 客户端
tests/                  单元 / 并发 / 服务端 / 浏览器端测试
artifacts/              人工核验截图（round-window.png、cold-37.png）
```

## 复现截图

`artifacts/round-window.png` 与 `artifacts/cold-37.png` 由无头 Chrome 对本地服务实拍，
分别对应默认样例与 37 份冷访问；底部网络审计显示恰好 2 次公开资料下载、证书正文合计 4096 字节。
