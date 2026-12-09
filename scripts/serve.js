#!/usr/bin/env node
// Static file server for the local exhibition fixture. No dependencies.
// Usage: node serve.js <root-dir> [port]   (port 0 = pick a free port)
const http = require("http");
const fs = require("fs");
const path = require("path");

const root = path.resolve(process.argv[2] || "site");
const port = Number(process.argv[3] || 0);

const TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".ttf": "font/ttf",
  ".woff2": "font/woff2",
  ".png": "image/png",
  ".svg": "image/svg+xml",
};

const server = http.createServer((req, res) => {
  let urlPath;
  try {
    urlPath = decodeURIComponent((req.url || "/").split("?")[0]);
  } catch {
    res.writeHead(400);
    res.end("bad request");
    return;
  }
  const rel = urlPath === "/" ? "index.html" : urlPath.replace(/^\/+/, "");
  const filePath = path.join(root, rel);
  if (!filePath.startsWith(root + path.sep) && filePath !== root) {
    res.writeHead(403);
    res.end("forbidden");
    return;
  }
  fs.readFile(filePath, (err, data) => {
    if (err) {
      res.writeHead(404, { "content-type": "text/plain; charset=utf-8" });
      res.end("not found");
      return;
    }
    const ext = path.extname(filePath).toLowerCase();
    // Fonts are immutable so repeated in-page face switching reuses the bytes
    // already fetched instead of creating extra font responses.
    const headers = {
      "content-type": TYPES[ext] || "application/octet-stream",
      "access-control-allow-origin": "*",
    };
    if (ext === ".ttf" || ext === ".woff2") {
      headers["cache-control"] = "public, max-age=31536000, immutable";
    } else {
      headers["cache-control"] = "no-store";
    }
    res.writeHead(200, headers);
    res.end(data);
  });
});

server.listen(port, "127.0.0.1", () => {
  const actual = server.address().port;
  console.log(`serving ${root} at http://127.0.0.1:${actual}/`);
});
