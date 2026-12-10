#!/usr/bin/env node
/* Headless sanity checks without a browser or network.
 * Verifies:
 *  1. script byte budgets straight from disk
 *  2. every synthetic .gz matches its .txt (Node zlib, independent ground truth)
 *  3. ZBE v1 layout produced by tools/make_data.py round-trips under a
 *     minimal Node re-implementation of the documented container
 *  4. corrupt fixtures really are corrupt
 */
"use strict";
const fs = require("fs");
const path = require("path");
const zlib = require("zlib");

const ROOT = path.join(__dirname, "..", "web");
const disk = function (rel) {
  return path.join(ROOT, rel.replace(/^\//, ""));
};
let failures = 0;
function check(name, cond, detail) {
  const ok = Boolean(cond);
  if (!ok) failures++;
  console.log((ok ? "PASS " : "FAIL ") + name + (detail ? " — " + detail : ""));
}

// ---- 1. byte budgets ----
const core = fs.statSync(path.join(ROOT, "js/core.js")).size;
const gzjs = fs.statSync(path.join(ROOT, "js/gzip-view.js")).size;
const zbejs = fs.statSync(path.join(ROOT, "js/zbe-view.js")).size;
check("core.js <= 3072 B", core <= 3072, core + " B");
check("gzip-view.js <= 11264 B", gzjs <= 11264, gzjs + " B");
check("zbe-view.js <= 13312 B", zbejs <= 13312, zbejs + " B");
check("core + gzip <= 14336 B (session w/o third format)",
      core + gzjs <= 14336, core + gzjs + " B");

// ---- 2. gzip fixtures against independent zlib ground truth ----
const catalog = JSON.parse(
  fs.readFileSync(path.join(ROOT, "data/catalog.json"), "utf8"));
for (const m of catalog.manuscripts) {
  const plain = fs.readFileSync(disk(m.plain), "utf8");
  const gz = fs.readFileSync(disk(m.gzip));
  let decoded;
  try { decoded = zlib.gunzipSync(gz).toString("utf8"); }
  catch (e) { decoded = "THREW:" + e.message; }
  check("gzip " + m.id + " gunzips to plaintext", decoded === plain,
        m.title + " (" + gz.length + " gz bytes)");
}

// corrupt gzip must fail
let corruptThrew = false;
try { zlib.gunzipSync(fs.readFileSync(path.join(ROOT, "data/gzip/corrupt.gz"))); }
catch (e) { corruptThrew = true; }
check("corrupt.gz is rejected by gunzip", corruptThrew);

// ---- 3. ZBE v1 minimal Node decoder (mirror of zbe-view.js) ----
function u16(b, p) { return b[p] | (b[p + 1] << 8); }
function u32(b, p) {
  return (b[p] | (b[p + 1] << 8) | (b[p + 2] << 16) | (b[p + 3] << 24)) >>> 0;
}
function zbeDecode(buf) {
  if (buf.slice(0, 4).toString("latin1") !== "ZBE1") throw new Error("magic");
  if (u16(buf, 4) !== 1) throw new Error("version");
  const frames = u16(buf, 6), declared = u32(buf, 8);
  let p = 12, raw = Buffer.alloc(declared), written = 0, check = 0;
  for (let f = 0; f < frames; f++) {
    const len = u32(buf, p); p += 4;
    for (let i = 0; i < len; i++) raw[written++] = (buf[p++] - 13 + 256) & 0xFF;
  }
  if (written !== declared) throw new Error("length");
  if (buf.slice(p + 4, p + 8).toString("latin1") !== "ZEND")
    throw new Error("footer");
  for (let i = 0; i < raw.length; i++) check ^= raw[i];
  if ((check >>> 0) !== u32(buf, p)) throw new Error("checksum");
  return raw.toString("utf8");
}
for (const m of catalog.manuscripts) {
  const plain = fs.readFileSync(disk(m.plain), "utf8");
  const buf = fs.readFileSync(disk(m.zbe));
  let decoded;
  try { decoded = zbeDecode(buf); } catch (e) { decoded = "THREW:" + e.message; }
  check("zbe " + m.id + " decodes to plaintext", decoded === plain, m.title);
}
let zbeCorruptThrew = false;
try { zbeDecode(fs.readFileSync(path.join(ROOT, "data/zbe/corrupt.zbe"))); }
catch (e) { zbeCorruptThrew = true; }
check("corrupt.zbe is rejected", zbeCorruptThrew);

// ---- 4. catalog internal consistency ----
for (const m of catalog.manuscripts) {
  const plain = fs.readFileSync(disk(m.plain), "utf8");
  check(m.id + " decodedBytes matches UTF-8 length",
        m.decodedBytes === Buffer.byteLength(plain, "utf8"));
  const chars = Array.from(plain);
  check(m.id + " catalog head/tail consistent",
        (m.head === chars.slice(0, 2).join("")) &&
        (m.tail === chars.slice(-2).join("") || plain === ""));
}

console.log("\n" + (failures === 0 ? "ALL NODE CHECKS PASSED"
                                   : failures + " CHECK(S) FAILED"));
process.exit(failures === 0 ? 0 : 1);
