#!/usr/bin/env node
/* Node equivalent of tools/make_data.py — same synthetic fixtures, standard
 * library only (fs/zlib). Use whichever runtime is available.
 * Run: node tools/make_data_node.js
 */
"use strict";
const fs = require("fs");
const path = require("path");
const zlib = require("zlib");

const DATA = path.join(__dirname, "..", "web", "data");
const DIRS = ["plain", "gzip", "zbe"].map(function (d) {
  return path.join(DATA, d);
});
DIRS.forEach(function (d) { fs.mkdirSync(d, { recursive: true }); });

const ROT = 13;
function rot(buf, k) {
  const out = Buffer.alloc(buf.length);
  for (let i = 0; i < buf.length; i++) out[i] = (buf[i] + k) & 0xFF;
  return out;
}
function u16(v) { return Buffer.from([v & 0xFF, (v >> 8) & 0xFF]); }
function u32(v) {
  return Buffer.from([v & 0xFF, (v >>> 8) & 0xFF,
                      (v >>> 16) & 0xFF, (v >>> 24) & 0xFF]);
}
function zbeEncode(text, frameSize) {
  frameSize = frameSize || 256;
  const raw = Buffer.from(text, "utf8");
  const n = Math.max(1, Math.ceil(raw.length / frameSize));
  const parts = [Buffer.from("ZBE1"), u16(1), u16(n), u32(raw.length)];
  let check = 0;
  for (const b of raw) check ^= b;
  for (let f = 0; f < n; f++) {
    const chunk = raw.subarray(f * frameSize, (f + 1) * frameSize);
    parts.push(u32(chunk.length), rot(chunk, ROT));
  }
  parts.push(u32(check >>> 0), Buffer.from("ZEND"));
  return Buffer.concat(parts);
}

// gzip member with FEXTRA | FNAME | FCOMMENT (RFC 1952), fixed MTIME.
function gzipWithHeader(text, extra, name, comment) {
  const raw = Buffer.from(text, "utf8");
  const deflate = zlib.deflateRawSync(raw, { level: 6 });
  const crc = zlib.crc32 ? zlib.crc32(raw) : crc32Js(raw);
  const head = Buffer.concat([
    Buffer.from([0x1f, 0x8b, 0x08, 0x04 | 0x08 | 0x10]),
    u32(1700000000), Buffer.from([0x00, 0xff]),
    u16(extra.length), extra,
    Buffer.from(name, "utf8"), Buffer.from([0]),
    Buffer.from(comment, "utf8"), Buffer.from([0]),
  ]);
  return Buffer.concat([head, deflate, u32(crc >>> 0), u32(raw.length)]);
}
function crc32Js(buf) { // fallback for very old Node
  let c = 0xFFFFFFFF;
  for (const b of buf) {
    c ^= b;
    for (let k = 0; k < 8; k++) c = (c & 1) ? (0xEDB88320 ^ (c >>> 1)) : (c >>> 1);
  }
  return (c ^ 0xFFFFFFFF) >>> 0;
}

const MANUSCRIPTS = [
  ["m1", "春晓稿", "春眠不觉晓，处处闻啼鸟。夜来风雨声，花落知多少。".repeat(4)],
  ["m2", "Emoji 稿",
   "装订台测试 📜✂️📦 首尾可见 😀 — 中间内容很长 — 结尾标记 🏁。"],
  ["m3", "空稿", ""],
  ["m4", "单字符稿", "终"],
  ["m5", "大稿", "段落一二三四五六七八九十。".repeat(400)],
];

const catalog = MANUSCRIPTS.map(function (row) {
  const id = row[0], title = row[1], text = row[2];
  const raw = Buffer.from(text, "utf8");
  fs.writeFileSync(path.join(DATA, "plain", id + ".txt"), text, "utf8");
  const gz = id === "m2"
    ? gzipWithHeader(text, Buffer.from("XYdemo-extra"), id, "synthetic comment")
    : zlib.gzipSync(raw, { level: 6, mtime: 1700000000 });
  fs.writeFileSync(path.join(DATA, "gzip", id + ".gz"), gz);
  fs.writeFileSync(path.join(DATA, "zbe", id + ".zbe"),
                   zbeEncode(text, id === "m5" ? 64 : 256));
  const crypto = require("crypto");
  return {
    id: id, title: title,
    plain: "/data/plain/" + id + ".txt",
    gzip: "/data/gzip/" + id + ".gz",
    zbe: "/data/zbe/" + id + ".zbe",
    decodedBytes: raw.length,
    sha256: crypto.createHash("sha256").update(raw).digest("hex").slice(0, 16),
    head: Array.from(text).slice(0, 2).join(""),
    tail: Array.from(text).slice(-2).join(""),
  };
});

// corrupt fixtures for boundary tests
const goodGz = zlib.gzipSync(Buffer.from("损坏测试正文", "utf8"),
                             { mtime: 1700000000 });
const badGz = Buffer.from(goodGz);
badGz[Math.floor(badGz.length / 2)] ^= 0xA5;
fs.writeFileSync(path.join(DATA, "gzip", "corrupt.gz"), badGz);

const goodZbe = zbeEncode("封装损坏测试正文内容", 8);
const badZbe = Buffer.from(goodZbe);
badZbe[14] ^= 0x5A; // first data frame: 12-byte main header + 4-byte length prefix
fs.writeFileSync(path.join(DATA, "zbe", "corrupt.zbe"), badZbe);

fs.writeFileSync(path.join(DATA, "catalog.json"),
                 JSON.stringify({ version: 1, manuscripts: catalog }, null, 2),
                 "utf8");
console.log("fixtures written:", catalog.length, "manuscripts + 2 corrupt files");
