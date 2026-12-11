// Browser-level verification using the locally installed Chrome in headless
// mode. Everything is served from an ephemeral 127.0.0.1 port; the throwaway
// profile directory lives in the OS temp dir and is deleted afterwards. No
// network access, no credentials, no external targets.

import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { access, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { once } from "node:events";

const { createServer } = await import("../server.mjs");

const CHROME_CANDIDATES = [
  process.env.CHROME_PATH,
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "/Applications/Chromium.app/Contents/MacOS/Chromium",
  "/usr/bin/google-chrome",
  "/usr/bin/chromium",
  "/usr/bin/chromium-browser",
].filter(Boolean);

async function findChrome() {
  for (const candidate of CHROME_CANDIDATES) {
    try {
      await access(candidate);
      return candidate;
    } catch {
      // next candidate
    }
  }
  throw new Error(
    "no local Chrome/Chromium found; install one locally or set CHROME_PATH (no network installs)",
  );
}

async function listen() {
  const server = createServer();
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const { port } = server.address();
  return { server, base: `http://127.0.0.1:${port}/` };
}

function runChrome(chrome, args, timeoutMs = 120_000) {
  return new Promise((resolve, reject) => {
    const child = spawn(chrome, args, { stdio: ["ignore", "pipe", "pipe"] });
    let out = "";
    let err = "";
    const timer = setTimeout(() => {
      child.kill("SIGKILL");
      reject(new Error(`chrome timed out after ${timeoutMs}ms\n${err.slice(-500)}`));
    }, timeoutMs);
    child.stdout.on("data", (d) => (out += d));
    child.stderr.on("data", (d) => (err += d));
    child.on("error", (e) => {
      clearTimeout(timer);
      reject(e);
    });
    child.on("close", (code) => {
      clearTimeout(timer);
      resolve({ code, out, err });
    });
  });
}

function chromeArgs(profile, url, budgetMs = 4000) {
  return [
    "--headless=new",
    "--disable-gpu",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    "--disable-background-networking",
    "--disable-component-update",
    "--disable-sync",
    "--metrics-recording-only",
    "--no-pings",
    `--user-data-dir=${profile}`,
    `--virtual-time-budget=${budgetMs}`,
    "--dump-dom",
    url,
  ];
}

async function withBrowser(base, fn) {
  const chrome = await findChrome();
  const profile = await mkdtemp(join(tmpdir(), "public-events-chrome-"));
  try {
    return await fn(chrome, profile);
  } finally {
    await rm(profile, { recursive: true, force: true });
  }
}

test("in-page self-test page passes all 12 assertions in headless Chrome", async () => {
  const { server, base } = await listen();
  try {
    await withBrowser(base, async (chrome, profile) => {
      const { code, out, err } = await runChrome(chrome, chromeArgs(profile, `${base}test.html`));
      assert.equal(code, 0, err.slice(-800));

      const status = out.match(/<span id="selftest-status"[^>]*>([^<]*)<\/span>/)?.[1]?.trim();
      const items = [...out.matchAll(/<li class="(ok|fail)">([^<]*)<\/li>/g)].map((m) => ({
        ok: m[1] === "ok",
        text: m[2].trim(),
      }));
      for (const item of items) console.log(`  ${item.ok ? "ok  " : "FAIL"} ${item.text}`);

      assert.equal(status, "PASS 12/12");
      assert.equal(items.length, 12);
      assert.equal(items.filter((i) => i.ok).length, 12);
    });
  } finally {
    server.close();
    await once(server, "close");
  }
});

test("product page selects the newest batch and its own export self-check passes", async () => {
  const { server, base } = await listen();
  try {
    await withBrowser(base, async (chrome, profile) => {
      const url = `${base}?batch=batch-2026-12-11&autotest=1`;
      const { code, out, err } = await runChrome(chrome, chromeArgs(profile, url));
      assert.equal(code, 0, err.slice(-800));

      const verdict = out.match(/data-autotest="([^"]+)"/)?.[1] ?? "<missing>";
      assert.equal(verdict, "pass");

      assert.match(out, /已选定 batch-2026-12-11/);

      // The rendered list is the selected batch only.
      assert.ok(out.includes("冬季公开夜谈"), "newest batch title rendered");
      assert.ok(!out.includes("跨年夜场次"), "older batch title absent");
      // No dossier anywhere in the DOM, including the preview textarea.
      assert.ok(!out.includes("INT-"));
      assert.ok(!out.includes("该行只是筹备人手记"));
      assert.ok(!out.includes("SUMMARY:场次标题"));

      const preview =
        out.match(/<textarea id="export-preview"[^>]*>([\s\S]*?)<\/textarea>/)?.[1] ?? "";
      const decoded = preview
        .replace(/&amp;/g, "&")
        .replace(/&lt;/g, "<")
        .replace(/&gt;/g, ">")
        .replace(/&quot;/g, '"');
      assert.ok(decoded.includes("SUMMARY:"), "preview holds the export");
      // Every physical export line must stay within the octet budget.
      const lines = (decoded.endsWith("\r\n") ? decoded.slice(0, -2) : decoded).split("\r\n");
      assert.ok(lines.length > 10, `preview physical lines: ${lines.length}`);
      for (const line of lines) {
        const octets = new TextEncoder().encode(line).length;
        assert.ok(octets <= 75, `preview line ${octets} octets: ${JSON.stringify(line)}`);
      }
      console.log(`page verdict ${verdict}; preview physical lines: ${lines.length}`);
    });
  } finally {
    server.close();
    await once(server, "close");
  }
});
