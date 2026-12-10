#!/usr/bin/env node
/**
 * Real HTTP verification runner (zero dependencies, Node >= 18).
 *
 * Spawns the actual server.py on 127.0.0.1 with an OS-assigned port and
 * speaks raw HTTP/1.1 over TCP. Synthetic data only; never leaves localhost.
 *
 * Run:
 *   node tests/verify_node.mjs
 */

import net from "node:net";
import { spawn } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.join(HERE, "..");
const LENGTH = 4096;
const HAVE = 3072;
const TAIL = LENGTH - HAVE;
const BUDGET = TAIL + LENGTH;
const OLD = Buffer.from(Array.from({ length: LENGTH }, (_, i) => (i + 1) % 251));
const NEW = Buffer.from(Array.from({ length: LENGTH }, (_, i) => (i + 2) % 251));
const OLD_ETAG = '"old-rev-4096"';
const NEW_ETAG = '"new-rev-4096"';

let passed = 0;
let failed = 0;
const failures = [];

function check(name, condition, detail = "") {
  if (condition) {
    passed += 1;
    console.log(`  PASS  ${name}${detail ? ` — ${detail}` : ""}`);
  } else {
    failed += 1;
    failures.push(`${name} ${detail}`);
    console.log(`  FAIL  ${name}${detail ? ` — ${detail}` : ""}`);
  }
}

function startServer() {
  return new Promise((resolve, reject) => {
    const child = spawn(
      process.platform === "win32" ? "python" : "python3",
      ["-I", path.join(ROOT, "server.py"), "--port", "0"],
      { cwd: ROOT, stdio: ["ignore", "pipe", "pipe"] },
    );
    let settled = false;
    const timer = setTimeout(() => {
      if (!settled) {
        settled = true;
        child.kill();
        reject(new Error("timeout waiting for server port"));
      }
    }, 10_000);
    child.stdout.on("data", (chunk) => {
      const line = chunk.toString();
      process.stdout.write(`[server] ${line}`);
      const m = line.match(/Serving on http:\/\/127\.0\.0\.1:(\d+)/);
      if (m && !settled) {
        settled = true;
        clearTimeout(timer);
        resolve({ child, port: Number(m[1]) });
      }
    });
    child.stderr.on("data", (chunk) => process.stderr.write(chunk));
    child.on("exit", (code) => {
      if (!settled) {
        settled = true;
        clearTimeout(timer);
        reject(new Error(`server exited early with code ${code}`));
      }
    });
  });
}

function rawRequest(port, { method = "GET", path: reqPath = "/image.bin", headers = {}, body } = {}) {
  return new Promise((resolve, reject) => {
    const socket = net.connect(port, "127.0.0.1");
    const chunks = [];
    const timer = setTimeout(() => {
      socket.destroy();
      reject(new Error("socket timeout"));
    }, 10_000);

    socket.on("data", (chunk) => {
      chunks.push(chunk);
    });
    socket.on("end", () => {
      clearTimeout(timer);
      const raw = Buffer.concat(chunks);
      // Header bytes are pure ASCII, so indexOf on the buffer gives the
      // exact byte offset (avoiding latin1 string-length drift).
      const sep = Buffer.from("\r\n\r\n");
      const split = raw.indexOf(sep);
      const headerBlock = raw.subarray(0, split).toString("latin1");
      const lines = headerBlock.split("\r\n");
      const statusLine = lines[0];
      const status = Number(statusLine.split(" ")[1]);
      const respHeaders = {};
      for (const line of lines.slice(1)) {
        const colon = line.indexOf(":");
        if (colon > 0) {
          respHeaders[line.slice(0, colon).trim().toLowerCase()] = line.slice(colon + 1).trim();
        }
      }
      const declaredLength = Number(respHeaders["content-length"] ?? 0);
      let bodyBuf = raw.subarray(split + sep.length);
      // HEAD responses (and empty 304/416) carry no body even when
      // Content-Length describes what GET would return.
      if (method === "HEAD" || declaredLength === 0 || status === 304 || status === 416) {
        bodyBuf = Buffer.alloc(0);
      } else if (bodyBuf.length > declaredLength) {
        bodyBuf = bodyBuf.subarray(0, declaredLength);
      }
      resolve({ status, headers: respHeaders, body: bodyBuf });
    });
    socket.on("error", (err) => {
      clearTimeout(timer);
      reject(err);
    });

    let payload = `${method} ${reqPath} HTTP/1.1\r\nHost: 127.0.0.1:${port}\r\nConnection: close\r\n`;
    for (const [k, v] of Object.entries(headers)) payload += `${k}: ${v}\r\n`;
    if (body) {
      payload += `Content-Length: ${Buffer.byteLength(body)}\r\n`;
    }
    payload += "\r\n";
    socket.write(payload);
    if (body) socket.write(body);
  });
}

async function setRevision(port, revision) {
  const res = await rawRequest(port, {
    method: "POST",
    path: "/control/revision",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ revision }),
  });
  if (res.status !== 200) throw new Error(`setRevision failed: ${res.status}`);
}

async function main() {
  console.log("Starting real server process ...");
  const { child, port } = await startServer();
  console.log(`Server up on 127.0.0.1:${port}\n`);

  try {
    await setRevision(port, "old");

    console.log("[synthetic revisions]");
    let r = await rawRequest(port);
    check("old full body is 4096 bytes and matches (i+1) mod 251",
      r.status === 200 && r.body.length === LENGTH && r.body.equals(OLD),
      `status=${r.status} len=${r.body.length} etag=${r.headers.etag}`);

    await setRevision(port, "new");
    r = await rawRequest(port);
    const allNew = r.body.equals(NEW);
    const noOldByte = r.body.every((b, i) => !(b === OLD[i] && b !== NEW[i]));
    check("new full body is 4096 bytes and every byte matches (i+2) mod 251",
      r.status === 200 && r.body.length === LENGTH && allNew && noOldByte,
      `etag=${r.headers.etag}`);

    await setRevision(port, "old");
    console.log("\n[Range — normal and boundary]");
    r = await rawRequest(port, { headers: { Range: `bytes=${HAVE}-${LENGTH - 1}` } });
    check("single tail range -> 206 / 1024 bytes",
      r.status === 206 && r.body.length === TAIL && r.body.equals(OLD.subarray(HAVE))
      && r.headers["content-range"] === `bytes ${HAVE}-${LENGTH - 1}/${LENGTH}`,
      `content-range=${r.headers["content-range"]}`);

    r = await rawRequest(port, { headers: { Range: `bytes=${HAVE}-` } });
    check("open-ended range bytes=3072- -> 206 / 1024",
      r.status === 206 && r.body.length === TAIL,
      `len=${r.body.length}`);

    r = await rawRequest(port, { headers: { Range: "bytes=-1024" } });
    check("suffix range bytes=-1024 -> last 1024 bytes",
      r.status === 206 && r.body.equals(OLD.subarray(LENGTH - 1024)),
      `len=${r.body.length}`);

    r = await rawRequest(port, { headers: { Range: "bytes=-9999" } });
    check("oversized suffix clamps to whole body",
      r.status === 206 && r.body.length === LENGTH && r.body.equals(OLD),
      `content-range=${r.headers["content-range"]}`);

    r = await rawRequest(port, { headers: { Range: "bytes=3072-9999" } });
    check("end beyond size is clamped to 4095",
      r.status === 206 && r.body.length === TAIL
      && r.headers["content-range"] === `bytes ${HAVE}-${LENGTH - 1}/${LENGTH}`);

    r = await rawRequest(port, { headers: { Range: "bytes=0-0" } });
    check("first byte range bytes=0-0", r.status === 206 && r.body.equals(OLD.subarray(0, 1)));
    r = await rawRequest(port, { headers: { Range: "bytes=4095-4095" } });
    check("last byte range bytes=4095-4095", r.status === 206 && r.body.equals(OLD.subarray(4095)));

    r = await rawRequest(port, { headers: { Range: "bytes=0-9,4090-4095" } });
    check("multi-range -> multipart/byteranges containing both parts",
      r.status === 206 && (r.headers["content-type"] || "").startsWith("multipart/byteranges")
      && r.body.includes("Content-Range: bytes 0-9/4096")
      && r.body.includes("Content-Range: bytes 4090-4095/4096"));

    console.log("\n[Range — unsatisfiable / malformed]");
    r = await rawRequest(port, { headers: { Range: "bytes=4096-" } });
    check("start at length -> 416 with Content-Range bytes */4096",
      r.status === 416 && r.headers["content-range"] === `bytes */${LENGTH}` && r.body.length === 0);

    r = await rawRequest(port, { headers: { Range: "bytes=-0" } });
    check("bytes=-0 -> 416", r.status === 416);

    r = await rawRequest(port, { headers: { Range: "bytes=100-50" } });
    check("inverted range -> 416", r.status === 416);

    for (const bad of ["bytes=abc", "bytes=10", "bytes=-", "bytes=,", "items=0-10"]) {
      r = await rawRequest(port, { headers: { Range: bad } });
      check(`malformed range "${bad}" ignored -> 200 full body`,
        r.status === 200 && r.body.length === LENGTH);
    }

    console.log("\n[If-Range / ETag — the reading session]");
    r = await rawRequest(port, {
      headers: { Range: `bytes=${HAVE}-${LENGTH - 1}`, "If-Range": OLD_ETAG },
    });
    check("same-revision reconnect: matching If-Range -> 206 tail 1024",
      r.status === 206 && r.body.length === TAIL && r.body.equals(OLD.subarray(HAVE)),
      `len=${r.body.length}`);
    const firstCost = r.body.length;

    await setRevision(port, "new");
    r = await rawRequest(port, {
      headers: { Range: `bytes=${HAVE}-${LENGTH - 1}`, "If-Range": OLD_ETAG },
    });
    check("revision changed: stale If-Range -> 200 full new 4096, no old bytes",
      r.status === 200 && r.body.length === LENGTH && r.body.equals(NEW)
      && r.headers.etag === NEW_ETAG && r.headers["content-range"] === undefined);
    const secondCost = r.body.length;

    check("session body total = 1024 + 4096 = 5120 (<= 5120 budget)",
      firstCost + secondCost === BUDGET && firstCost + secondCost <= 5120,
      `${firstCost} + ${secondCost} = ${firstCost + secondCost}`);

    r = await rawRequest(port, {
      headers: { Range: `bytes=${HAVE}-`, "If-Range": 'W/"old-rev-4096"' },
    });
    check("weak If-Range validator is ignored: Range still applies -> 206",
      r.status === 206 && r.body.length === TAIL);

    r = await rawRequest(port, {
      headers: { Range: `bytes=${HAVE}-`, "If-Range": "Wed, 21 Oct 2099 07:28:00 GMT" },
    });
    check("fresh date If-Range -> 206", r.status === 206 && r.body.length === TAIL);

    r = await rawRequest(port, {
      headers: { Range: `bytes=${HAVE}-`, "If-Range": "Wed, 21 Oct 2020 07:28:00 GMT" },
    });
    check("stale date If-Range -> 200 full body",
      r.status === 200 && r.body.length === LENGTH);

    r = await rawRequest(port, {
      headers: { Range: `bytes=${HAVE}-`, "If-Range": "not-a-validator" },
    });
    check("garbage If-Range -> 200 full body", r.status === 200 && r.body.length === LENGTH);

    console.log("\n[conditional GET / HEAD / static / control]");
    r = await rawRequest(port, { headers: { "If-None-Match": NEW_ETAG } });
    check("If-None-Match current ETag -> 304 empty body",
      r.status === 304 && r.body.length === 0 && r.headers.etag === NEW_ETAG);
    r = await rawRequest(port, { headers: { "If-None-Match": "*" } });
    check("If-None-Match: * -> 304", r.status === 304 && r.body.length === 0);
    await setRevision(port, "old");
    r = await rawRequest(port, { headers: { "If-None-Match": NEW_ETAG } });
    check("If-None-Match mismatched -> 200 full body",
      r.status === 200 && r.body.length === LENGTH);

    r = await rawRequest(port, { method: "HEAD", headers: { Range: `bytes=${HAVE}-${LENGTH - 1}` } });
    check("HEAD single range: 206 headers, zero body, Content-Length 1024",
      r.status === 206 && r.body.length === 0 && r.headers["content-length"] === String(TAIL));

    r = await rawRequest(port, { headers: { Range: "bytes=0-99" } });
    check("Range without If-Range still applies -> 206 / 100 bytes",
      r.status === 206 && r.body.length === 100 && r.body.equals(OLD.subarray(0, 100))
      && r.headers["content-range"] === `bytes 0-99/${LENGTH}`);

    r = await rawRequest(port, { method: "HEAD", headers: { Range: "bytes=0-9,4090-4095" } });
    check("HEAD multi-range: multipart headers, zero body, non-zero declared length",
      r.status === 206 && r.body.length === 0
      && (r.headers["content-type"] || "").startsWith("multipart/byteranges")
      && Number(r.headers["content-length"]) > 0);

    r = await rawRequest(port, { path: "/" });
    check("browser entry / served as HTML",
      r.status === 200 && (r.headers["content-type"] || "").includes("text/html")
      && r.body.toString("utf8").includes("4096"));

    r = await rawRequest(port, { path: "/../server.py" });
    check("path traversal blocked -> 404", r.status === 404);

    r = await rawRequest(port, {
      method: "POST", path: "/control/revision",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ revision: "middle" }),
    });
    check("unknown revision rejected -> 400", r.status === 400);

    console.log("\n[repeated budget stability]");
    const budgets = [];
    for (let i = 0; i < 5; i += 1) {
      await setRevision(port, "old");
      const a = await rawRequest(port, {
        headers: { Range: `bytes=${HAVE}-${LENGTH - 1}`, "If-Range": OLD_ETAG },
      });
      await setRevision(port, "new");
      const b = await rawRequest(port, {
        headers: { Range: `bytes=${HAVE}-${LENGTH - 1}`, "If-Range": OLD_ETAG },
      });
      budgets.push(a.body.length + b.body.length);
    }
    check("five full sessions stay at exactly 5120 body bytes each",
      budgets.every((v) => v === BUDGET), budgets.join(","));
  } finally {
    child.kill();
    await new Promise((res) => child.on("exit", res));
  }

  console.log(`\nResult: ${passed} passed, ${failed} failed`);
  if (failed) {
    console.error("Failures:\n" + failures.map((f) => ` - ${f}`).join("\n"));
    process.exit(1);
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
