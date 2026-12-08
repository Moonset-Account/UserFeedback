// src/codec.js
// Compact, dependency-free undo-archive codec.
//
// Primary format "FTU1": line-oriented UTF-8 text.
//   line 1: magic "FTU1"
//   line 2: "<rows>\t<cols>"
//   line 3..: "<cellIndex>\t<escapedPreviousValue>"
// Each edit contributes exactly one inverse record (the value the cell held
// BEFORE that round). Coordinates are flattened as index = r*cols + c.
//
// Optional transport "FTUZ1": the FTU1 text is UTF-8 encoded, LZ77 compressed
// with a tiny byte-oriented compressor, then base64 encoded (pure ASCII).
// serializeArchive() returns whichever representation has fewer UTF-8 bytes.
// parseArchive() transparently reads both.

export const MAGIC_PLAIN = 'FTU1';
export const MAGIC_PACKED = 'FTUZ1';
export const BUDGET_BYTES = 16 * 1024; // 16 KiB = 16384 bytes

export function utf8Bytes(text) {
  if (typeof TextEncoder !== 'undefined') return new TextEncoder().encode(text).length;
  if (typeof Buffer !== 'undefined') return Buffer.byteLength(text, 'utf8');
  return unescape(encodeURIComponent(text)).length;
}

export function utf8ToBytes(text) {
  if (typeof TextEncoder !== 'undefined') return new TextEncoder().encode(text);
  return Uint8Array.from(Buffer.from(text, 'utf8'));
}

export function bytesToUtf8(bytes) {
  if (typeof TextDecoder !== 'undefined') return new TextDecoder('utf-8').decode(bytes);
  return Buffer.from(bytes).toString('utf8');
}

// --- FTU1 escaping ---------------------------------------------------------
// Raw tab/LF/CR/backslash and C0/DEL controls are escaped so that record and
// field separators can never appear inside a value. All other characters
// (including CJK and emoji) are kept as-is and serialized as raw UTF-8.

export function escapeValue(value) {
  const v = String(value);
  let out = '';
  for (const ch of v) {
    const code = ch.codePointAt(0);
    if (ch === '\\') out += '\\\\';
    else if (ch === '\n') out += '\\n';
    else if (ch === '\r') out += '\\r';
    else if (ch === '\t') out += '\\t';
    else if (code < 0x20 || code === 0x7f) {
      out += '\\u' + code.toString(16).padStart(4, '0');
    } else {
      out += ch;
    }
  }
  return out;
}

export function unescapeValue(text) {
  let out = '';
  for (let k = 0; k < text.length; k++) {
    const ch = text[k];
    if (ch !== '\\') {
      out += ch;
      continue;
    }
    const esc = text[++k];
    if (esc === '\\') out += '\\';
    else if (esc === 'n') out += '\n';
    else if (esc === 'r') out += '\r';
    else if (esc === 't') out += '\t';
    else if (esc === 'u') {
      const hex = text.slice(k + 1, k + 5);
      if (!/^[0-9a-fA-F]{4}$/.test(hex)) throw new Error('FTU1: bad \\u escape');
      k += 4;
      out += String.fromCharCode(parseInt(hex, 16));
    } else {
      throw new Error('FTU1: unknown escape \\' + esc);
    }
  }
  return out;
}

export function serializeFTU1({ rows, cols, entries }) {
  const lines = [MAGIC_PLAIN, rows + '\t' + cols];
  for (const [index, oldValue] of entries) {
    lines.push(String(index) + '\t' + escapeValue(oldValue));
  }
  return lines.join('\n');
}

export function parseFTU1(text) {
  if (typeof text !== 'string') throw new Error('FTU1: archive must be text');
  const lines = text.split('\n');
  if (lines[0] !== MAGIC_PLAIN) throw new Error('FTU1: bad magic');
  if (lines.length < 2) throw new Error('FTU1: missing header');
  const head = lines[1].split('\t');
  const rows = Number(head[0]);
  const cols = Number(head[1]);
  if (!Number.isInteger(rows) || !Number.isInteger(cols) || rows <= 0 || cols <= 0) {
    throw new Error('FTU1: bad dimensions');
  }
  const entries = [];
  for (let k = 2; k < lines.length; k++) {
    const line = lines[k];
    if (line === '') continue; // tolerate a trailing blank line
    const tab = line.indexOf('\t');
    if (tab <= 0) throw new Error('FTU1: malformed record at line ' + (k + 1));
    const index = Number(line.slice(0, tab));
    if (!Number.isInteger(index) || index < 0) throw new Error('FTU1: bad cell index');
    entries.push([index, unescapeValue(line.slice(tab + 1))]);
  }
  return { rows, cols, entries };
}

// --- Base64 (byte-safe, no dependencies) -----------------------------------

const B64_ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';

export function bytesToBase64(bytes) {
  let out = '';
  for (let i = 0; i < bytes.length; i += 3) {
    const b0 = bytes[i];
    const b1 = i + 1 < bytes.length ? bytes[i + 1] : 0;
    const b2 = i + 2 < bytes.length ? bytes[i + 2] : 0;
    const n = (b0 << 16) | (b1 << 8) | b2;
    out += B64_ALPHABET[(n >> 18) & 63];
    out += B64_ALPHABET[(n >> 12) & 63];
    out += i + 1 < bytes.length ? B64_ALPHABET[(n >> 6) & 63] : '=';
    out += i + 2 < bytes.length ? B64_ALPHABET[n & 63] : '=';
  }
  return out;
}

export function base64ToBytes(text) {
  const clean = String(text).replace(/[^A-Za-z0-9+/=]/g, '');
  const bytes = [];
  for (let i = 0; i < clean.length; i += 4) {
    const c0 = B64_ALPHABET.indexOf(clean[i]);
    const c1 = B64_ALPHABET.indexOf(clean[i + 1]);
    const c2ch = clean[i + 2];
    const c3ch = clean[i + 3];
    const c2 = c2ch === '=' || c2ch === undefined ? -1 : B64_ALPHABET.indexOf(c2ch);
    const c3 = c3ch === '=' || c3ch === undefined ? -1 : B64_ALPHABET.indexOf(c3ch);
    if (c0 < 0 || c1 < 0) throw new Error('FTUZ1: bad base64');
    const n = (c0 << 18) | (c1 << 12) | ((c2 < 0 ? 0 : c2) << 6) | (c3 < 0 ? 0 : c3);
    bytes.push((n >> 16) & 255);
    if (c2 >= 0) bytes.push((n >> 8) & 255);
    if (c3 >= 0) bytes.push(n & 255);
  }
  return new Uint8Array(bytes);
}

// --- Minimal LZ77 (block-flagged tokens) -----------------------------------
//
// Token stream grouped in blocks of up to 8 items. Each block starts with a
// flags byte (bit b set => item b is a match, otherwise a literal byte).
//   literal item: 1 byte
//   match item:   lengthCode (len-3, 0..255) + distance low byte + high byte
// Distances are 1..4096, lengths 3..258. Overlapping matches (distance 1)
// are allowed, which gives cheap run-length behavior.

const LZ_WINDOW = 4096;
const LZ_MIN_MATCH = 3;
const LZ_MAX_MATCH = 258;

function lzItems(input) {
  const n = input.length;
  const items = [];
  const hash = new Map(); // 24-bit trigram key -> recent positions (newest first)
  let i = 0;
  while (i < n) {
    let matchLen = 0;
    let matchDist = 0;
    if (i + 2 < n) {
      const key = ((input[i] << 16) | (input[i + 1] << 8) | input[i + 2]) >>> 0;
      const candidates = hash.get(key);
      if (candidates) {
        const tried = Math.min(candidates.length, 8);
        for (let c = 0; c < tried; c++) {
          const j = candidates[c];
          const dist = i - j;
          if (dist <= 0 || dist > LZ_WINDOW) continue;
          const maxLen = Math.min(LZ_MAX_MATCH, n - i);
          let len = 0;
          while (len < maxLen && input[j + len] === input[i + len]) len++;
          if (len > matchLen) {
            matchLen = len;
            matchDist = dist;
            if (len >= 64) break;
          }
        }
      }
      let positions = hash.get(key);
      if (!positions) {
        positions = [];
        hash.set(key, positions);
      }
      positions.unshift(i);
      if (positions.length > 16) positions.length = 16;
    }
    if (matchLen >= LZ_MIN_MATCH) {
      items.push({ m: true, len: matchLen - LZ_MIN_MATCH, dist: matchDist });
      i += matchLen;
    } else {
      items.push({ m: false, b: input[i] });
      i += 1;
    }
  }
  return items;
}

export function lzCompress(input) {
  const items = lzItems(input);
  const out = [];
  for (let p = 0; p < items.length; p += 8) {
    const group = items.slice(p, p + 8);
    let flags = 0;
    group.forEach((it, bi) => {
      if (it.m) flags |= 1 << bi;
    });
    out.push(flags & 255);
    for (const it of group) {
      if (it.m) {
        out.push(it.len & 255);
        out.push(it.dist & 255);
        out.push((it.dist >> 8) & 255);
      } else {
        out.push(it.b & 255);
      }
    }
  }
  return new Uint8Array(out);
}

export function lzDecompress(data) {
  const out = [];
  let p = 0;
  while (p < data.length) {
    const flags = data[p++];
    for (let bi = 0; bi < 8; bi++) {
      if (p >= data.length) break;
      if ((flags >> bi) & 1) {
        const len = data[p++] + LZ_MIN_MATCH;
        const dist = data[p++] | (data[p++] << 8);
        if (dist <= 0 || dist > LZ_WINDOW) throw new Error('FTUZ1: bad match distance');
        for (let t = 0; t < len; t++) {
          const byte = out[out.length - dist];
          if (byte === undefined) throw new Error('FTUZ1: match out of range');
          out.push(byte);
        }
      } else {
        out.push(data[p++]);
      }
    }
  }
  return new Uint8Array(out);
}

export function packText(text) {
  const compressed = lzCompress(utf8ToBytes(text));
  return MAGIC_PACKED + '\n' + bytesToBase64(compressed);
}

export function unpackText(packed) {
  const nl = packed.indexOf('\n');
  if (nl < 0) throw new Error('FTUZ1: missing header');
  const payload = packed.slice(nl + 1);
  const compressed = base64ToBytes(payload);
  const raw = lzDecompress(compressed);
  return bytesToUtf8(raw);
}

// Choose the smallest valid UTF-8 serialization. The persisted archive is the
// exact string whose UTF-8 byte length the budget check measures.
export function serializeArchive(archive) {
  const plain = serializeFTU1(archive);
  const plainBytes = utf8Bytes(plain);
  const packed = packText(plain);
  const packedBytes = utf8Bytes(packed);
  if (packedBytes < plainBytes) {
    return { text: packed, encoding: MAGIC_PACKED, bytes: packedBytes, plainBytes };
  }
  return { text: plain, encoding: MAGIC_PLAIN, bytes: plainBytes, plainBytes };
}

export function parseArchive(text) {
  if (typeof text !== 'string') throw new Error('archive must be text');
  const head = text.slice(0, MAGIC_PACKED.length);
  if (head === MAGIC_PACKED || text.startsWith(MAGIC_PACKED + '\n') || text.startsWith(MAGIC_PACKED + '\r')) {
    return parseFTU1(unpackText(text));
  }
  return parseFTU1(text);
}
