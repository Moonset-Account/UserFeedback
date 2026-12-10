#!/usr/bin/env node
/* Verifies the *actual browser modules* (gzip-view.js, zbe-view.js) under
 * Node against Node's zlib ground truth. Requires generated fixtures.
 * Run: node tools/verify-modules.js
 */
"use strict";
const fs = require("fs");
const path = require("path");
const zlib = require("zlib");

global.window = global; // modules attach decoders to window
require(path.join(__dirname, "..", "web", "js", "gzip-view.js"));
require(path.join(__dirname, "..", "web", "js", "zbe-view.js"));

const DATA = path.join(__dirname, "..", "web", "data");
const disk = function (rel) {
  return path.join(DATA, "..", rel.replace(/^\//, ""));
};
let failures = 0;
function check(name, cond, detail) {
  if (!cond) failures++;
  console.log((cond ? "PASS " : "FAIL ") + name + (detail ? " — " + detail : ""));
}

if (!fs.existsSync(path.join(DATA, "catalog.json"))) {
  console.error("fixtures missing — run node tools/make_data_node.js first");
  process.exit(2);
}
const catalog = JSON.parse(
  fs.readFileSync(path.join(DATA, "catalog.json"), "utf8")).manuscripts;

for (const m of catalog) {
  const u8 = new Uint8Array(fs.readFileSync(disk(m.gzip)));
  const want = fs.readFileSync(disk(m.plain), "utf8");

  const pure = GzipView.decodePure(u8);
  check("pure-JS inflate " + m.id, pure === want, m.title);

  // native path emulation: DecompressionStream exists on Node 18+
  if (typeof DecompressionStream !== "undefined") {
    GzipView.decode(u8).then(function (text) {
      check("GzipView.decode (stream path) " + m.id, text === want, m.title);
    }).catch(function (e) { check("stream decode " + m.id, false, e.message); });
  }

  const zbeBytes = new Uint8Array(fs.readFileSync(disk(m.zbe)));
  check("ZBE decode " + m.id, ZbeView.decode(zbeBytes) === want, m.title);
}

// corrupt inputs must reject
const corruptGz = new Uint8Array(
  fs.readFileSync(path.join(DATA, "gzip", "corrupt.gz")));
let gzThrew = false;
try { GzipView.decodePure(corruptGz); } catch (e) { gzThrew = true; }
check("corrupt gzip rejected", gzThrew);

const corruptZbe = new Uint8Array(
  fs.readFileSync(path.join(DATA, "zbe", "corrupt.zbe")));
let zbeThrew = false;
try { ZbeView.decode(corruptZbe); } catch (e) { zbeThrew = true; }
check("corrupt zbe rejected", zbeThrew);

// ZBE round trips including boundaries
["", "终", "a", "emoji 😀 测试".repeat(30)].forEach(function (t, i) {
  check("ZBE round trip #" + i, ZbeView.decode(ZbeView.encode(t, 8)) === t);
});

// CRC32 spot check against zlib.crc32 when available
if (zlib.crc32) {
  const buf = Buffer.from("123456789", "utf8");
  check("CRC32 RFC 1952 check vector",
        GzipView.crc32(new Uint8Array(buf)) === (zlib.crc32(buf) >>> 0));
}

Promise.resolve().then(function () {
  setTimeout(function () {
    console.log("\n" + (failures === 0 ? "ALL MODULE CHECKS PASSED"
                                       : failures + " MODULE CHECK(S) FAILED"));
    process.exit(failures ? 1 : 0);
  }, 50);
});
