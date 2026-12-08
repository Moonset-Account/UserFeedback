// tools/serve.js — 零依赖本地静态服务器，仅监听 127.0.0.1。
// 根目录为工作区（浏览器入口在 public/，共享逻辑在 src/）。
// 用法：node tools/serve.js [port]   （默认 8080，打开 http://127.0.0.1:8080/）

import { createServer } from "node:http";
import { stat, readFile } from "node:fs/promises";
import { join, normalize, extname, sep, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const entry = join(root, "public", "index.html");
const port = Number(process.argv[2]) || 8080;

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".css": "text/css; charset=utf-8"
};

const server = createServer(async function (req, res) {
  try {
    const pathname = decodeURIComponent(new URL(req.url, "http://127.0.0.1").pathname);
    let filePath = pathname === "/" ? entry : normalize(join(root, pathname));
    if (filePath !== root && !filePath.startsWith(root + sep)) {
      res.writeHead(403, { "content-type": "text/plain; charset=utf-8" });
      res.end("Forbidden");
      return;
    }
    const st = await stat(filePath).catch(function () { return null; });
    if (st && st.isDirectory()) filePath = join(filePath, "index.html");
    const body = await readFile(filePath);
    res.writeHead(200, {
      "content-type": MIME[extname(filePath)] || "application/octet-stream",
      "cache-control": "no-store"
    });
    res.end(body);
  } catch (err) {
    res.writeHead(404, { "content-type": "text/plain; charset=utf-8" });
    res.end("Not Found");
  }
});

server.listen(port, "127.0.0.1", function () {
  console.log("静态服务已启动: http://127.0.0.1:" + port + "/ （根目录 " + root + "）");
});
