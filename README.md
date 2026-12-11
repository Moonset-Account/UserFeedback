# 离线印样包（本地合成演示）

纯本地、零依赖的静态站点。两个公开语种（en、fr）各有 512 字节清单，共用一张 4096 字节封面；内部语种（staff）的同名封面与内页**只存在于 `fixtures/`，从不对外提供**。

## 题目对应关系

| 题目要求 | 实现 |
| --- | --- |
| 外部浏览器只能打开公开语种的清单与封面 | `server.js` 使用**精确路径白名单**；其余一律硬 404，且从不读取 `fixtures/` |
| 内部语种有同名封面 | `fixtures/internal-staff/cover.bin` 与公开封面同名、内容不同，含内部标记 |
| 公开的两个地区共用一张图 | en/fr 清单声明同一 `cover.path` 与同一 `sha256`，运行时只下载一次 |
| 页面语言从法语切回英语时，后到的旧地区清单偶尔覆盖当前下载链接 | `LocaleSelection` 用单调递增序号 + 语种双重校验；旧响应只记录 `staleIgnored`，绝不写入状态 |
| 当前语言的离线副本能独立打开 | 下载内容是自包含 HTML：封面以 `data:` URI 内嵌，无 script / link / 外链 |
| 公开响应中未获准内页的标记出现次数为零 | Node 侧 `lib/contract.mjs` 定义标记清单，服务器对每个响应正文做审计，测试逐响应统计 |
| 两份清单各 512 字节，封面 4096 字节；冷页来回切换后正文合计 ≤ 5120 字节 | 构建器按字节精确生成；缓存 + 在途去重；浏览器端用 CDP 实测正文长度 |

## 运行

需要 Node.js ≥ 20（开发环境为 v24）。**无需 `npm install`，不联网。**

```bash
node scripts/build-assets.mjs     # 生成 512/512/4096 字节资源与内部样本（幂等）
node server.js                    # 启动本地静态服务
# 浏览器打开 http://127.0.0.1:4173/
```

服务默认绑定 `127.0.0.1:4173`，可用 `PORT` / `HOST` 覆盖。

页面操作：

1. 点击 **English** 或 **Français** 获取对应清单与共享封面。
2. 展开 **Reproduce a late response (race lab)**，把 Français 延迟设为约 900ms，
   点 **Français** 后立刻点 **English**。
3. 观察：状态行提示忽略了迟到的法语响应；下载链接、标题、预览、语言标记
   保持为当前语言 English。

## 测试

```bash
node --test --test-force-exit tests/core.test.js tests/server.test.js   # 逻辑 + HTTP，无浏览器
node --test --test-force-exit tests/e2e.test.js                         # 真实 Chrome（CDP）
node --test --test-force-exit tests/core.test.js tests/server.test.js tests/e2e.test.js  # 全部
```

E2E 会启动本机 Chrome 的无头实例（`--headless=new`，独立临时 profile，仅访问
`127.0.0.1` 与 `data:` URI）。若 Chrome 不在默认路径：

```bash
CHROME_PATH="/path/to/Chrome" node --test --test-force-exit tests/e2e.test.js
```

测试启动前会自动核对磁盘资源尺寸，必要时调用同一构建器补齐，因此单独运行任一
测试文件都可以。

### 正常条件覆盖

- 冷启动选 en / fr：清单各请求一次、封面一次；下载链接 `proof-pack-en.html` / `proof-pack-fr.html`。
- 独立副本：清空文档后注入离线 HTML 并屏蔽 `http(s)` 请求，封面仍解码为 64×64；
  另以 `file://` 真实文件方式再验证一次。
- 离线副本无脚本、无样式表、无任何非 `data:` / `#` 引用。

### 边界条件覆盖

- 清单字节数不足或多出 1 字节 → 拒绝（`expected 512`）。
- 语种串位（拿 fr 清单当 en 用）→ `locale-mismatch`，不会应用。
- 封面内容被篡改 → 摘要不符，失败关闭，不渲染。
- 迟到的法语响应在切回英语后到达 → 记为 stale，不覆盖下载链接。
- 迟到的响应同时又是错误响应 → 两者都不复活旧状态。
- 并发重复请求 → 在途去重，只传输一次。
- 非法语种（`de`、路径穿越串、空值等）→ 不发任何网络请求。
- `GET/HEAD` 以外的方法 → 405；`HEAD` 返回精确 `content-length` 且无正文。
- `?delay=` 只改变延迟，不改变任何正文字节；负值被忽略，上限 3000ms。
- 目录穿越、编码穿越、`%00`、staff/fixtures 路径 → 全部 404，且 404 正文不含标记。

## 可核验点

- `public/data/en.json` = 512 B，`public/data/fr.json` = 512 B，`public/assets/cover.bin` = 4096 B。
- 两份清单的 `cover.sha256` 相同，且等于封面实际摘要。
- 任一公开响应正文中内部标记出现次数为 0（测试逐响应断言）。
- 浏览器实测三份正文之和恰为 5120 字节；暖切换后仍为 5120，且无重复请求。
- 离线副本在断网、`file://` 下均可独立显示封面。

## 目录结构

```
public/          对外提供：index.html、app.js、core.mjs、styles.css、data/*.json、assets/cover.bin
lib/contract.mjs Node 专用发布契约（标记清单、字节预算），不在白名单内
scripts/         资源构建器（确定性、原子写入）
server.js        白名单静态服务 + 响应正文审计
tests/           逻辑、HTTP、真实浏览器三层测试
fixtures/        内部样本，从不对外提供（含同名封面与标记）
```

## 防御性数据最小化

- 只使用合成数据；封面为脚本生成的 64×64 渐变 PNG，无任何真实素材。
- 请求携带 `credentials: 'omit'`、`referrerPolicy: 'no-referrer'`、`redirect: 'error'`。
- 响应固定 `no-store`、`nosniff`、`frame-ancestors 'none'`，CSP `default-src 'none'`。
- 服务不读取环境凭据、不代理外部请求、不解码执行任何输入。
