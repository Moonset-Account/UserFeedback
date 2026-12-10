/* zbe-view.js — lazy loaded. Decoder for the local "ZBE v1" container.
 *
 * Layout (all integers little-endian):
 *   "ZBE1" | u16 version | u16 frame_count | u32 decoded_len
 *   repeated frame_count times: u32 frame_len | rot(+13) payload bytes
 *   u32 xor_checksum | "ZEND"
 *
 * This is a deliberately simple, *documented* reversible transform — it is
 * not a security boundary. The module also exposes encode() so tests can
 * verify genuine round trips without any external dependency.
 */
(function () {
  "use strict";
  var Z = (window.ZbeView = {});
  var ROT = 13;

  function rot(data, k) {
    var out = new Uint8Array(data.length);
    for (var i = 0; i < data.length; i++) out[i] = (data[i] + k) & 0xFF;
    return out;
  }
  Z.rot = rot;

  function u16(u8, p) { return u8[p] | (u8[p + 1] << 8); }
  function u32(u8, p) {
    return (u8[p] | (u8[p + 1] << 8) | (u8[p + 2] << 16) |
            (u8[p + 3] << 24)) >>> 0;
  }

  Z.decode = function (u8) {
    var minHead = 4 + 2 + 2 + 4;
    if (u8.length < minHead + 4 + 4) throw new Error("ZBE: file too short");
    var magic = String.fromCharCode(u8[0], u8[1], u8[2], u8[3]);
    if (magic !== "ZBE1") throw new Error("ZBE: bad magic");
    var version = u16(u8, 4);
    if (version !== 1) throw new Error("ZBE: unsupported version " + version);
    var frameCount = u16(u8, 6);
    if (frameCount < 1) throw new Error("ZBE: zero frames");
    var decodedLen = u32(u8, 8);
    if (decodedLen > u8.length)
      throw new Error("ZBE: declared length exceeds container size");

    var raw;
    try { raw = new Uint8Array(decodedLen); }
    catch (e) { throw new Error("ZBE: cannot allocate payload"); }
    var p = minHead, written = 0, check = 0;
    for (var f = 0; f < frameCount; f++) {
      if (p + 4 > u8.length) throw new Error("ZBE: truncated frame header");
      var frameLen = u32(u8, p);
      p += 4;
      if (p + frameLen > u8.length) throw new Error("ZBE: truncated frame body");
      var frame = rot(u8.subarray(p, p + frameLen), 256 - ROT);
      p += frameLen;
      if (written + frameLen > decodedLen)
        throw new Error("ZBE: frame overflow (declared length exceeded)");
      if (frameLen) raw.set(frame, written);
      written += frameLen;
    }
    if (written !== decodedLen)
      throw new Error("ZBE: short payload (" + written + "/" + decodedLen + ")");
    if (p + 8 > u8.length) throw new Error("ZBE: missing footer");
    var wantCheck = u32(u8, p);
    var endMagic = String.fromCharCode(u8[p + 4], u8[p + 5], u8[p + 6], u8[p + 7]);
    if (endMagic !== "ZEND") throw new Error("ZBE: bad footer magic");
    for (var i = 0; i < raw.length; i++) check ^= raw[i];
    if ((check >>> 0) !== wantCheck) throw new Error("ZBE: checksum mismatch");
    return new TextDecoder("utf-8", { fatal: true }).decode(raw);
  };

  // Encoder (test/round-trip aid). Mirrors tools/make_data.py.
  Z.encode = function (text, frameSize) {
    frameSize = frameSize || 256;
    var raw = new TextEncoder().encode(text);
    var n = Math.max(1, Math.ceil(raw.length / frameSize));
    var h = new Uint8Array(12);
    setStr(h, 0, "ZBE1");
    h[4] = 1; h[5] = 0; h[6] = n & 0xFF; h[7] = (n >> 8) & 0xFF;
    setU32(h, 8, raw.length);
    var parts = [h];
    var check = 0;
    for (var i = 0; i < raw.length; i++) check ^= raw[i];
    for (var f = 0; f < n; f++) {
      var chunk = raw.subarray(f * frameSize, (f + 1) * frameSize);
      var body = rot(chunk, ROT);
      var fh = new Uint8Array(4);
      setU32(fh, 0, body.length);
      parts.push(fh, body);
    }
    var foot = new Uint8Array(8);
    setU32(foot, 0, check >>> 0);
    setStr(foot, 4, "ZEND");
    parts.push(foot);
    var total = parts.reduce(function (a, b) { return a + b.length; }, 0);
    var out = new Uint8Array(total), off = 0;
    parts.forEach(function (b) { out.set(b, off); off += b.length; });
    return out;
  };

  function setU32(u8, p, v) {
    u8[p] = v & 0xFF; u8[p + 1] = (v >>> 8) & 0xFF;
    u8[p + 2] = (v >>> 16) & 0xFF; u8[p + 3] = (v >>> 24) & 0xFF;
  }
  function setStr(u8, p, s) {
    for (var i = 0; i < s.length; i++) u8[p + i] = s.charCodeAt(i);
  }
})();
