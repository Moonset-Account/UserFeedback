/**
 * server.mjs — 本地静态发布服务器（零依赖，仅监听 127.0.0.1）
 *
 * 用法：node src/server.mjs [--port 8120] [--root publish|publish-before-clean]
 *
 * 行为：
 *  - 相对目录静态资源按磁盘文件提供；
 *  - 资源地址（如 site-a/assets/widget.js?v=v2）按 resource-map.json 映射到
 *    版本化文件（widget.v2.js）；裸路径或未知版本不映射，按普通静态处理 → 404；
 *  - 所有响应带 Cache-Control: no-store，模拟关闭缓存、空缓存预检；
 *  - /__stats 与 /__stats/reset 暴露/重置本地统计；
 *  - /precheck-engine.mjs 虚拟路由，供浏览器控制台加载同一份预检引擎；
 *  - 拒绝路径穿越（%2e%2e、绝对路径等一律归一化后限制在根目录内）。
 */

import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { extname, join, normalize, resolve, sep, dirname } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT_DIR = resolve(HERE, '..');

function parseArgs(argv) {
  const args = { port: 8120, root: join(ROOT_DIR, 'publish') };
  for (let i = 2; i < argv.length; i += 1) {
    if (argv[i] === '--port') args.port = Number(argv[++i]);
    else if (argv[i] === '--root') args.root = resolve(argv[++i]);
  }
  return args;
}

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.txt': 'text/plain; charset=utf-8',
};

function createStats() {
  return {
    allRequests: [],          // 每个请求一行（方法、路径、状态）
    status200Count: 0,        // 全部 200 响应（含入口 HTML、工具页）
    originBodyResponses: 0,   // 仅统计真正返回映射资源正文的 200
    resetAt: new Date().toISOString(),
  };
}

async function startServer({ port, root }) {
  const resourceMap = JSON.parse(await readFile(join(root, 'resource-map.json'), 'utf8'));
  const stats = createStats();

  /** 路径穿越防御：归一化后必须仍位于 root 之内 */
  function safeTarget(rootDir, urlPathname) {
    const decoded = decodeURIComponent(urlPathname);
    const target = normalize(join(rootDir, decoded));
    const rootWithSep = rootDir.endsWith(sep) ? rootDir : rootDir + sep;
    if (target !== rootDir && !target.startsWith(rootWithSep)) return null;
    return target;
  }

  /** 查找查询串版本映射：site/<path>?v=<version> → 磁盘版本文件 */
  function matchMappedResource(pathname, searchParams) {
    const segments = pathname.split('/').filter(Boolean);
    if (segments.length < 2) return null;
    const [siteId, ...rest] = segments;
    const site = resourceMap.sites[siteId];
    if (!site) return null;
    const relPath = rest.join('/');
    const version = searchParams.get('v');
    if (!version) return null;
    return (
      site.addresses.find(
        (a) => a.path === relPath && a.query.v === version
      ) ?? null
    );
  }

  const server = createServer(async (req, res) => {
    const url = new URL(req.url, 'http://127.0.0.1');
    const finish = (status, extraHeaders = {}) => {
      res.writeHead(status, {
        'Cache-Control': 'no-store',
        'X-Content-Type-Options': 'nosniff',
        ...extraHeaders,
      });
      res.end();
      stats.allRequests.push({
        method: req.method, path: req.url, status, at: new Date().toISOString(),
      });
      if (status === 200) stats.status200Count += 1;
    };

    try {
      // 统计接口
      if (url.pathname === '/__stats' && req.method === 'GET') {
        const body = JSON.stringify(stats, null, 2);
        res.writeHead(200, {
          'Content-Type': 'application/json; charset=utf-8',
          'Cache-Control': 'no-store',
        });
        res.end(body);
        return;
      }
      if (url.pathname === '/__stats/reset' && req.method === 'POST') {
        Object.assign(stats, createStats());
        res.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
        res.end(JSON.stringify({ reset: true }));
        return;
      }

      // 浏览器控制台使用的共享引擎（虚拟路由，源码不在发布目录内）
      if (url.pathname === '/precheck-engine.mjs') {
        const engine = await readFile(join(HERE, 'precheck-engine.mjs'), 'utf8');
        res.writeHead(200, {
          'Content-Type': 'text/javascript; charset=utf-8',
          'Cache-Control': 'no-store',
        });
        res.end(engine);
        stats.allRequests.push({ method: req.method, path: req.url, status: 200 });
        stats.status200Count += 1;
        return;
      }

      // 1) 先尝试查询串版本映射
      const mapped = matchMappedResource(url.pathname, url.searchParams);
      if (mapped) {
        const segments = url.pathname.split('/').filter(Boolean);
        const target = join(root, segments[0], mapped.diskFile);
        if (safeTarget(root, `/${segments[0]}/${mapped.diskFile}`) === null) {
          return finish(403);
        }
        const body = await readFile(target);
        res.writeHead(200, {
          'Content-Type': mapped.contentType,
          'Cache-Control': 'no-store',
        });
        res.end(body);
        stats.allRequests.push({ method: req.method, path: req.url, status: 200, mapped: true });
        stats.status200Count += 1;
        stats.originBodyResponses += 1; // 源站实际返回了资源正文
        return;
      }

      // 2) 普通静态文件（目录请求回退到 index.html）
      let target = safeTarget(root, url.pathname);
      if (target === null) return finish(403);
      const info = await stat(target).catch(() => null);
      if (info?.isDirectory()) {
        target = join(target, 'index.html');
      }
      const fileInfo = await stat(target).catch(() => null);
      if (!fileInfo || !fileInfo.isFile()) return finish(404);
      const body = await readFile(target);
      res.writeHead(200, {
        'Content-Type': MIME_TYPES[extname(target)] ?? 'application/octet-stream',
        'Cache-Control': 'no-store',
      });
      res.end(body);
      stats.allRequests.push({ method: req.method, path: req.url, status: 200 });
      stats.status200Count += 1;
    } catch (err) {
      if (err?.code === 'ENOENT') return finish(404);
      res.writeHead(500, {
        'Content-Type': 'text/plain; charset=utf-8',
        'Cache-Control': 'no-store',
      });
      res.end(`server error: ${err.message}`);
    }
  });

  await new Promise((resolveListen) => server.listen(port, '127.0.0.1', resolveListen));
  return {
    server,
    port: server.address().port,
    getStats: () => JSON.parse(JSON.stringify(stats)),
    resetStats: () => Object.assign(stats, createStats()),
  };
}

// 直接执行时启动常驻服务
if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  const args = parseArgs(process.argv);
  const instance = await startServer(args);
  console.log(`[server] 根目录: ${args.root}`);
  console.log(`[server] 监听: http://127.0.0.1:${instance.port}`);
  console.log(`[server] 浏览器入口: http://127.0.0.1:${instance.port}/__console/`);
  console.log('[server] 所有响应均带 Cache-Control: no-store');
}

export { startServer };
