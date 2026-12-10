/* gzip-view.js — lazy loaded. RFC 1952 parse + RFC 1951 inflate.
 * Prefers DecompressionStream; ships a dependency-free inflate fallback
 * so the panel still works on engines without the stream API. */
(function () {
  "use strict";
  var G = (window.GzipView = {});

  // ---------- CRC32 ----------
  var CRC_TABLE = (function () {
    var t = new Uint32Array(256);
    for (var n = 0; n < 256; n++) {
      var c = n;
      for (var k = 0; k < 8; k++) c = (c & 1) ? (0xEDB88320 ^ (c >>> 1)) : (c >>> 1);
      t[n] = c >>> 0;
    }
    return t;
  })();

  function crc32(bytes) {
    var c = 0xFFFFFFFF;
    for (var i = 0; i < bytes.length; i++)
      c = CRC_TABLE[(c ^ bytes[i]) & 0xFF] ^ (c >>> 8);
    return (c ^ 0xFFFFFFFF) >>> 0;
  }

  // ---------- bit reader over a DEFLATE byte stream ----------
  function BitReader(buf) {
    this.buf = buf; this.pos = 0; this.bit = 0; this.acc = 0; this.nbits = 0;
  }
  BitReader.prototype.align = function () { this.acc = 0; this.nbits = 0; };
  BitReader.prototype.bit1 = function () {
    if (!this.nbits) { this.acc = this.buf[this.pos++]; this.nbits = 8; }
    var v = this.acc & 1;
    this.acc >>>= 1; this.nbits--;
    return v;
  };
  BitReader.prototype.bits = function (n) {
    var v = 0;
    for (var i = 0; i < n; i++) v |= this.bit1() << i;
    return v;
  };

  // Build canonical Huffman table. counts[len] = number of codes of that length.
  function buildTable(counts, symbols) {
    var maxLen = counts.length - 1;
    var table = new Int32Array(1 << Math.max(1, maxLen)).fill(-1);
    var code = 0, next = new Int32Array(maxLen + 1);
    for (var len = 1; len <= maxLen; len++) {
      code = (code + (counts[len - 1] || 0)) << 1;
      next[len] = code;
    }
    for (var s = 0; s < symbols.length; s++) {
      var L = symbols[s].len;
      if (L === 0) continue;
      var c = next[L]++;
      var rev = 0, x = c;
      for (var j = 0; j < L; j++) { rev = (rev << 1) | (x & 1); x >>= 1; }
      var step = 1 << (maxLen - L), idx = rev * step;
      for (var p = 0; p < step; p++) table[idx + p] = s;
    }
    return { table: table, maxLen: maxLen, used: maxLen > 0 };
  }

  function decodeSym(br, t) {
    if (!t.used) throw new Error("empty Huffman table");
    var code = 0;
    for (var len = 1; len <= t.maxLen; len++) {
      code |= br.bit1() << (len - 1);
      var s = t.table[code << (t.maxLen - len)];
      if (s >= 0) return s;
    }
    throw new Error("bad Huffman code");
  }

  // ---------- RFC 1951 inflate (raw deflate, no zlib wrapper) ----------
  var LEN_BASE = [3,4,5,6,7,8,9,10,11,13,15,17,19,23,27,31,35,43,51,59,67,83,99,115,131,163,195,227,258];
  var LEN_EXTRA = [0,0,0,0,0,0,0,0,1,1,1,1,2,2,2,2,3,3,3,3,4,4,4,4,5,5,5,5,0];
  var DIST_BASE = [1,2,3,4,5,7,9,13,17,25,33,49,65,97,129,193,257,385,513,769,1025,1537,2049,3073,4097,6145,8193,12289,16385,24577];
  var DIST_EXTRA = [0,0,0,0,1,1,2,2,3,3,4,4,5,5,6,6,7,7,8,8,9,9,10,10,11,11,12,12,13,13];

  function fixedTables() {
    var litSyms = [];
    for (var i = 0; i < 288; i++) {
      var len = i < 144 ? 8 : (i < 256 ? 9 : (i < 280 ? 7 : 8));
      litSyms.push({ len: len });
    }
    var litCounts = [0,0,0,0,0,0,0,0,0,0];
    litSyms.forEach(function (s) { litCounts[s.len] = (litCounts[s.len] || 0) + 1; });
    var distSyms = [];
    for (var d = 0; d < 30; d++) distSyms.push({ len: 5 });
    var distCounts = [0,0,0,0,0,30];
    return { lit: buildTable(litCounts, litSyms),
             dist: buildTable(distCounts, distSyms) };
  }

  function dynamicTables(br) {
    var hlit = br.bits(5) + 257, hdist = br.bits(5) + 1, hclen = br.bits(4) + 4;
    var ORDER = [16,17,18,0,8,7,9,6,10,5,11,4,12,3,13,2,14,1,15];
    var clenLens = new Array(19).fill(0);
    for (var i = 0; i < hclen; i++) clenLens[ORDER[i]] = br.bits(3);
    var clenSyms = clenLens.map(function (len) { return { len: len }; });
    var clenCounts = [0,0,0,0,0,0,0];
    clenLens.forEach(function (L) { if (L) clenCounts[L]++; });
    var clenTable = buildTable(clenCounts, clenSyms);

    var lens = [], total = hlit + hdist;
    while (lens.length < total) {
      var sym = decodeSym(br, clenTable);
      if (sym < 16) lens.push(sym);
      else if (sym === 16) {
        var rep = br.bits(2) + 3, prev = lens[lens.length - 1];
        for (var r = 0; r < rep; r++) lens.push(prev);
      } else if (sym === 17) {
        var z = br.bits(3) + 3;
        for (var r2 = 0; r2 < z; r2++) lens.push(0);
      } else {
        var z2 = br.bits(7) + 11;
        for (var r3 = 0; r3 < z2; r3++) lens.push(0);
      }
    }
    function part(n) {
      var syms = lens.slice(0, n).map(function (L) { return { len: L }; });
      var counts = new Array(16).fill(0);
      lens.slice(0, n).forEach(function (L) { if (L) counts[L]++; });
      return buildTable(counts, syms);
    }
    return { lit: part(hlit), dist: part(hdist) };
  }

  function inflate(buf) {
    var br = new BitReader(buf);
    var out = [], bfinal = 0;
    var fixed = null;
    do {
      bfinal = br.bit1();
      var btype = br.bits(2);
      if (btype === 0) {                 // stored block
        br.align();
        var len = br.buf[br.pos] | (br.buf[br.pos + 1] << 8);
        br.pos += 4;                      // skip LEN + NLEN
        for (var q = 0; q < len; q++) out.push(br.buf[br.pos++]);
      } else {
        var tables = btype === 1 ? (fixed || (fixed = fixedTables()))
                                 : dynamicTables(br);
        while (true) {
          var s = decodeSym(br, tables.lit);
          if (s < 256) out.push(s);
          else if (s === 256) break;
          else {
            var li = s - 257;
            var length = LEN_BASE[li] + br.bits(LEN_EXTRA[li]);
            var ds = decodeSym(br, tables.dist);
            var dist = DIST_BASE[ds] + br.bits(DIST_EXTRA[ds]);
            var start = out.length - dist;
            for (var k = 0; k < length; k++) out.push(out[start + k]);
          }
        }
      }
    } while (!bfinal);
    return new Uint8Array(out);
  }
  G.inflate = inflate;

  // ---------- RFC 1952 gzip member parsing ----------
  function parseMember(u8) {
    if (u8[0] !== 0x1f || u8[1] !== 0x8b) throw new Error("not gzip");
    if (u8[2] !== 8) throw new Error("unsupported CM " + u8[2]);
    var flg = u8[3], p = 10;
    function zstr() { var s = p; while (u8[p]) p++; p++; return s; }
    if (flg & 0x04) p += 2 + (u8[p] | (u8[p + 1] << 8));   // FEXTRA
    if (flg & 0x08) zstr();                                 // FNAME
    if (flg & 0x10) zstr();                                 // FCOMMENT
    if (flg & 0x02) p += 2;                                 // FHCRC
    var trailer = u8.length - 8;
    var raw = inflate(u8.subarray(p, trailer));
    var wantCrc = u8[trailer] | (u8[trailer + 1] << 8) |
                  (u8[trailer + 2] << 16) | (u8[trailer + 3] << 24);
    var wantSize = u8[trailer + 4] | (u8[trailer + 5] << 8) |
                   (u8[trailer + 6] << 16) | ((u8[trailer + 7] << 24) >>> 0);
    if ((crc32(raw) >>> 0) !== (wantCrc >>> 0)) throw new Error("CRC32 mismatch");
    if (raw.length !== wantSize) throw new Error("ISIZE mismatch");
    return raw;
  }

  function nativeGunzip(u8) {
    if (!("DecompressionStream" in window)) return Promise.reject(new Error("no native"));
    try {
      var ds = new DecompressionStream("gzip");
      var stream = new Blob([u8]).stream().pipeThrough(ds);
      return new Response(stream).arrayBuffer().then(function (ab) {
        return new Uint8Array(ab);
      });
    } catch (e) { return Promise.reject(e); }
  }

  G.decode = function (u8) {
    return nativeGunzip(u8).catch(function () {
      return parseMember(u8);          // pure-JS path (also used when forced)
    }).then(function (raw) {
      return new TextDecoder("utf-8", { fatal: true }).decode(raw);
    });
  };

  // Test hook: force the dependency-free inflate implementation.
  G.decodePure = function (u8) {
    var raw = parseMember(u8);
    return new TextDecoder("utf-8", { fatal: true }).decode(raw);
  };
  G.crc32 = crc32;
})();
