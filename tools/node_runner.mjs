// Headless runner for Node 16. It starts a real localhost static server and
// injects an http.get shim, then executes the exact same harness used in the
// browser. Run via: node --experimental-vm-modules is NOT required; plain ESM.
import http from "http";
import fs from "fs";
import path from "path";
import url from "url";
import { runScenario, TEST_CONSTANTS } from "../js/harness.js";

const ROOT = path.resolve(path.dirname(url.fileURLToPath(import.meta.url)), "..");
const HOST = "127.0.0.1";
const MIME = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".txt": "text/plain; charset=utf-8",
  ".css": "text/css; charset=utf-8",
};

function startServer() {
  return new Promise((resolve) => {
    const server = http.createServer((req, res) => {
      const pathname = decodeURIComponent(url.parse(req.url).pathname);
      let filePath = path.normalize(path.join(ROOT, pathname));
      if (!filePath.startsWith(ROOT)) {
        res.writeHead(403).end("forbidden");
        return;
      }
      if (req.url.endsWith("/")) filePath = path.join(filePath, "index.html");
      fs.readFile(filePath, (err, data) => {
        if (err) {
          res.writeHead(404).end("not found");
          return;
        }
        res.writeHead(200, {
          "Content-Type": MIME[path.extname(filePath)] || "application/octet-stream",
          "Content-Length": data.length,
        });
        res.end(data);
      });
    });
    server.listen(0, HOST, () => resolve(server));
  });
}

// Shim used by js/http.js when global fetch is unavailable. Returns the exact
// number of bytes the server sent (Content-Length), so the meter is truthful.
globalThis.__nodeHttpGet = function nodeHttpGet(target) {
  return new Promise((resolve, reject) => {
    const req = http.get(target, (res) => {
      if (res.statusCode !== 200) {
        res.resume();
        reject(new Error(`GET ${target} failed: HTTP ${res.statusCode}`));
        return;
      }
      const chunks = [];
      res.on("data", (c) => chunks.push(c));
      res.on("end", () => {
        const buf = Buffer.concat(chunks);
        resolve({ text: buf.toString("utf8"), bytes: buf.length });
      });
    });
    req.on("error", reject);
  });
};

function fmtMeter(m) {
  return `${m.bytes}B / ${m.requests} requests`;
}

async function main() {
  const server = await startServer();
  const { port } = server.address();
  const base = `http://${HOST}:${port}`;
  const scenarios = process.argv.slice(2);
  const targets = scenarios.length ? scenarios : ["scenario-a", "scenario-b"];
  let failures = 0;
  try {
    console.log(`静态服务: ${base}  (根目录 ${ROOT})`);
    console.log(`达标线: 32 次拖动 / 朴素基线 4096B / 缓存上限 ${TEST_CONSTANTS.BUDGET}B\n`);
    for (const scenario of targets) {
      console.log(`================ ${scenario} ================`);
      try {
        const report = await runScenario(base, scenario);
        for (const c of report.checks) {
          console.log(`  [PASS] ${c.name}${c.detail ? `  (${c.detail})` : ""}`);
        }
        console.log("  --- 外部读取汇总 ---");
        console.log(`  朴素 zh: ${fmtMeter(report.naive.zh)}`);
        console.log(`  朴素 en: ${fmtMeter(report.naive.en)}`);
        console.log(`  缓存 zh: ${fmtMeter(report.cached.zh)}`);
        console.log(`  缓存 en: ${fmtMeter(report.cached.en)}`);
        const totalCached = report.cached.zh.bytes + report.cached.en.bytes;
        console.log(`  缓存两轮合计: ${totalCached}B (单语言 <= 256B，中英 8 份合计上限 ${TEST_CONSTANTS.BUDGET}B)`);
      } catch (err) {
        failures += 1;
        console.error(`  [FAIL] ${scenario}: ${err.message}`);
      }
      console.log("");
    }
  } finally {
    server.close();
  }
  if (failures) {
    console.error(`存在 ${failures} 个失败场景`);
    process.exit(1);
  }
  console.log("全部场景通过。");
}

main();
