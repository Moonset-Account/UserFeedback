// Minimal Chrome DevTools Protocol client built only on Node 20+ built-ins
// (global WebSocket / fetch). No npm install, no Playwright/Puppeteer.

import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import net from "node:net";
import os from "node:os";
import { fileURLToPath } from "node:url";

export const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
export const WEB_DIR = path.join(REPO_ROOT, "web");
export const RESULTS_DIR = path.join(REPO_ROOT, "tests", "results");
export const SHOT_DIR = path.join(RESULTS_DIR, "screenshots");

export const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export function pickFreePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.unref();
    server.on("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const port = server.address().port;
      server.close(() => resolve(port));
    });
  });
}

export function findChrome() {
  const fromEnv = process.env.CHROME_BIN;
  if (fromEnv && fs.existsSync(fromEnv)) return fromEnv;
  const candidates = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/opt/google/chrome/chrome",
    "/snap/bin/chromium"
  ];
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) return candidate;
  }
  for (const bin of ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome"]) {
    const result = spawnSync("which", [bin], { encoding: "utf8" });
    if (result.status === 0 && result.stdout.trim()) return result.stdout.trim();
  }
  return null;
}

export async function waitForHttp(url, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  let lastError = null;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url);
      return response;
    } catch (error) {
      lastError = error;
      await sleep(100);
    }
  }
  throw new Error(`HTTP endpoint not ready within ${timeoutMs}ms: ${url} (${lastError?.message || "unknown"})`);
}

/** Start the exact documented static server: python3 -m http.server --directory web. */
export function startStaticServer({ port, root = WEB_DIR } = {}) {
  const args = ["-m", "http.server", String(port), "--bind", "127.0.0.1", "--directory", root];
  const proc = spawn("python3", args, { cwd: REPO_ROOT, stdio: ["ignore", "pipe", "pipe"] });
  let output = "";
  proc.stdout.on("data", (chunk) => { output += chunk.toString(); });
  proc.stderr.on("data", (chunk) => { output += chunk.toString(); });
  proc.on("exit", (code, signal) => {
    output += `\n[server exited code=${code} signal=${signal}]`;
  });
  return {
    proc,
    output: () => output,
    stop() {
      try { proc.kill("SIGTERM"); } catch { /* already gone */ }
    }
  };
}

/** Launch headless Chrome with an ephemeral debugging port and return CDP port. */
export async function launchChrome({ chromeBin, userDataDir, width = 1280, height = 900 }) {
  fs.mkdirSync(userDataDir, { recursive: true });
  const args = [
    "--headless=new",
    "--no-sandbox",
    "--disable-gpu",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    "--disable-background-networking",
    "--disable-sync",
    "--remote-debugging-port=0",
    `--user-data-dir=${userDataDir}`,
    `--window-size=${width},${height}`,
    "about:blank"
  ];
  const proc = spawn(chromeBin, args, { stdio: ["ignore", "pipe", "pipe"] });
  let stderr = "";
  proc.stderr.on("data", (chunk) => { stderr += chunk.toString(); });

  const portFile = path.join(userDataDir, "DevToolsActivePort");
  let cdpPort = null;
  const deadline = Date.now() + 25000;
  while (Date.now() < deadline) {
    if (proc.exitCode !== null) {
      throw new Error(`Chrome exited early (code=${proc.exitCode}):\n${stderr.slice(-2000)}`);
    }
    if (fs.existsSync(portFile)) {
      const lines = fs.readFileSync(portFile, "utf8").trim().split(/\r?\n/);
      if (lines[0] && /^\d+$/.test(lines[0])) {
        cdpPort = Number(lines[0]);
        break;
      }
    }
    await sleep(80);
  }
  if (!cdpPort) {
    throw new Error(`Timed out waiting for Chrome DevToolsActivePort:\n${stderr.slice(-2000)}`);
  }
  await waitForHttp(`http://127.0.0.1:${cdpPort}/json/version`);
  const version = await (await fetch(`http://127.0.0.1:${cdpPort}/json/version`)).json();
  return {
    proc,
    cdpPort,
    browserVersion: version.Browser || "unknown",
    stop() {
      try { proc.kill("SIGTERM"); } catch { /* ignore */ }
    }
  };
}

export async function listPageTargets(cdpPort) {
  const response = await fetch(`http://127.0.0.1:${cdpPort}/json/list`);
  if (!response.ok) throw new Error(`/json/list HTTP ${response.status}`);
  return response.json();
}

export function makeTempProfileDir() {
  return fs.mkdtempSync(path.join(os.tmpdir(), "crop-race-cdp-"));
}

/** Minimal promise-based CDP session over a page target WebSocket. */
export class CDP {
  constructor(ws) {
    this.ws = ws;
    this.nextId = 1;
    this.pending = new Map();
    this.eventListeners = new Set();
    ws.addEventListener("message", (event) => {
      let message;
      try {
        const raw = typeof event.data === "string" ? event.data : Buffer.from(event.data).toString();
        message = JSON.parse(raw);
      } catch {
        return;
      }
      if (message.id !== undefined && message.id !== null) {
        const pending = this.pending.get(message.id);
        if (!pending) return;
        this.pending.delete(message.id);
        if (message.error) {
          pending.reject(new Error(message.error.message || JSON.stringify(message.error)));
        } else {
          pending.resolve(message.result);
        }
      } else {
        for (const listener of this.eventListeners) {
          try { listener(message); } catch { /* listener bugs must not kill session */ }
        }
      }
    });
  }

  static async connect(url) {
    const ws = new WebSocket(url);
    await new Promise((resolve, reject) => {
      ws.addEventListener("open", resolve, { once: true });
      ws.addEventListener("error", () => reject(new Error(`WebSocket connect failed: ${url}`)), { once: true });
    });
    return new CDP(ws);
  }

  send(method, params = {}) {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  onEvent(listener) {
    this.eventListeners.add(listener);
    return () => this.eventListeners.delete(listener);
  }

  close() {
    try { this.ws.close(); } catch { /* ignore */ }
  }
}
