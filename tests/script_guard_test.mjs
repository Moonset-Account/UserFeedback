/*
 * Pure-logic test for the calibration scripts' exactly-once guard.
 * Uses a minimal in-process DOM stub; no browser, no network, no deps.
 * Run from the repository root:
 *   node tests/script_guard_test.mjs
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");

function makeDom(readyState) {
  const listeners = new Map();
  const body = { children: [], appendChild(node) { this.children.push(node); } };
  const document = {
    readyState,
    body,
    listeners,
    createElement(tag) {
      return {
        tag,
        id: null,
        textContent: "",
        attrs: {},
        setAttribute(name, value) { this.attrs[name] = value; },
      };
    },
    getElementById(id) {
      return body.children.find((node) => node.id === id) || null;
    },
    addEventListener(event, fn) {
      listeners.set(event, fn);
    },
  };
  return { document, listeners };
}

function runScript(scriptPath, { readyState = "complete" } = {}) {
  const { document, listeners } = makeDom(readyState);
  const context = { document };
  vm.createContext(context);
  vm.runInContext(readFileSync(scriptPath, "utf8"), context, {
    filename: scriptPath,
  });
  return { document, listeners };
}

function assertOneMarker(document, release) {
  const markers = document.body.children.filter(
    (node) => node.id === "cal-marker",
  );
  assert.equal(markers.length, 1, "exactly one marker element");
  assert.equal(markers[0].attrs["data-cal-release"], release);
  assert.equal(markers[0].textContent, `calibration:${release}`);
  return markers[0];
}

// Current release: mounts immediately when DOM is ready.
{
  const { document } = runScript(join(root, "dist", "calibration.js"));
  assertOneMarker(document, "cal-2026-12-09");
}

// Current release: defers until DOMContentLoaded while the DOM is loading.
{
  const { document, listeners } = runScript(
    join(root, "dist", "calibration.js"),
    { readyState: "loading" },
  );
  assert.equal(document.body.children.length, 0);
  assert.equal(listeners.size, 1);
  listeners.get("DOMContentLoaded")();
  assertOneMarker(document, "cal-2026-12-09");
}

// Exactly-once guard: a second evaluation in the same DOM must not duplicate.
{
  const { document, listeners } = makeDom("loading");
  const context = { document };
  vm.createContext(context);
  const source = readFileSync(join(root, "dist", "calibration.js"), "utf8");
  vm.runInContext(source, context);
  vm.runInContext(source, context); // simulated duplicate evaluation
  assert.equal(listeners.size, 1, "only one DOMContentLoaded listener");
  listeners.get("DOMContentLoaded")();
  assertOneMarker(document, "cal-2026-12-09");
}

// Previous fixture mounts the previous marker when executed directly — this
// is precisely why SRI must stop it from ever being executed in the page.
{
  const { document } = runScript(
    join(root, "stale-fixture", "calibration.js"),
  );
  assertOneMarker(document, "cal-2026-11-11");
}

console.log("script_guard_test: all assertions passed");
