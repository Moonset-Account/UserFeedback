#!/usr/bin/env node
// Zero-dependency local static server + synthetic batch API.
// Binds to 127.0.0.1 only. No outbound network access, no credentials.

import http from "node:http";
import { readFile } from "node:fs/promises";
import { extname, join, normalize, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { BATCHES, batchPublicSummary } from "./public/data/batches.mjs";
import { toPublicEvent } from "./public/lib/ics.mjs";

const ROOT = join(fileURLToPath(new URL(".", import.meta.url)), "public");
const HOST = "127.0.0.1";
const PORT = Number(process.env.PORT ?? 8080);

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".ics": "text/calendar; charset=utf-8",
  ".svg": "image/svg+xml",
};

function sendJson(res, status, body) {
  const payload = JSON.stringify(body);
  res.writeHead(status, {
    "content-type": "application/json; charset=utf-8",
    "cache-control": "no-store",
    "content-length": Buffer.byteLength(payload),
  });
  res.end(payload);
}

function publicBatch(batch) {
  return {
    ...batchPublicSummary(batch),
    events: batch.events.map((event) => toPublicEvent(event)),
  };
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export function clampDelay(raw) {
  const value = Number(raw);
  if (!Number.isFinite(value) || value < 0) return 0;
  return Math.min(Math.floor(value), 2_000);
}

async function handleApi(req, res, url) {
  if (url.pathname === "/api/batches") {
    sendJson(res, 200, { batches: BATCHES.map(batchPublicSummary) });
    return true;
  }
  if (url.pathname === "/api/batch") {
    const id = url.searchParams.get("id");
    const batch = BATCHES.find((item) => item.id === id);
    if (!batch) {
      sendJson(res, 404, { error: "unknown batch" });
      return true;
    }
    await sleep(clampDelay(url.searchParams.get("delay")));
    const internal = url.searchParams.get("view") !== "public";
    sendJson(res, 200, internal ? batch : publicBatch(batch));
    return true;
  }
  if (url.pathname === "/api/health") {
    sendJson(res, 200, { ok: true });
    return true;
  }
  return false;
}

async function serveStatic(req, res, url) {
  if (req.method !== "GET" && req.method !== "HEAD") {
    res.writeHead(405, { allow: "GET, HEAD" });
    res.end();
    return;
  }
  const pathname = decodeURIComponent(url.pathname);
  if (pathname.includes("\0")) {
    res.writeHead(400);
    res.end();
    return;
  }
  const relative = normalize(pathname === "/" ? "/index.html" : pathname).replace(/^[/\\]+/u, "");
  if (relative.split(sep).includes("..") || relative.startsWith("..")) {
    res.writeHead(403);
    res.end();
    return;
  }
  const file = join(ROOT, relative);
  if (!file.startsWith(ROOT + sep) && file !== ROOT) {
    res.writeHead(403);
    res.end();
    return;
  }
  try {
    const data = await readFile(file);
    res.writeHead(200, {
      "content-type": MIME[extname(file)] ?? "application/octet-stream",
      "cache-control": "no-store",
      "x-content-type-options": "nosniff",
    });
    res.end(req.method === "HEAD" ? undefined : data);
  } catch {
    res.writeHead(404, { "content-type": "text/plain; charset=utf-8" });
    res.end("not found");
  }
}

export function createServer() {
  return http.createServer(async (req, res) => {
    try {
      const url = new URL(req.url, `http://${HOST}:${PORT}`);
      if (await handleApi(req, res, url)) return;
      await serveStatic(req, res, url);
    } catch (error) {
      if (!res.headersSent) {
        res.writeHead(500, { "content-type": "text/plain; charset=utf-8" });
        res.end(`internal error: ${error?.message ?? "unknown"}`);
      } else {
        res.end();
      }
    }
  });
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const server = createServer();
  server.listen(PORT, HOST, () => {
    const base = `http://${HOST}:${PORT}/`;
    console.log(`public events page: ${base}`);
    console.log(`self-test harness:  ${base}test.html`);
    console.log(`sample calendar:    ${base}api/batch?id=batch-2026-12-11&view=public`);
  });
}
