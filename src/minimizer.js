// 数据最小化与百分号编码处理（纯函数，不发起任何网络请求）
// 外发索引只允许保留：卷别、公开稿号（路径末段文件名）、行、列。
// 用户名/用户信息、目录前缀、主机、查询参数与片段一律不得进入外发文本。

const CONTROL_CHAR_RE = /[\x00-\x1f]/g;
const HEX = /^[0-9A-Fa-f]{2}$/;

/**
 * 把 UTF-16 中的孤立代理项替换为 U+FFFD，避免脏数据污染后续处理。
 */
export function replaceLoneSurrogates(str) {
  let out = "";
  for (let i = 0; i < str.length; i++) {
    const code = str.charCodeAt(i);
    if (code >= 0xd800 && code <= 0xdbff) {
      const next = str.charCodeAt(i + 1);
      if (next >= 0xdc00 && next <= 0xdfff) {
        out += str[i] + str[i + 1];
        i++;
      } else {
        out += "�";
      }
    } else if (code >= 0xdc00 && code <= 0xdfff) {
      out += "�";
    } else {
      out += str[i];
    }
  }
  return out;
}

/**
 * 防御性 decodeURIComponent：
 * - 正常路径整体解码，非 ASCII 文件名照常显示；
 * - 遇到坏百分号/截断的 UTF-8 序列不抛错，按字节降级解码，
 *   非法字节保留原文，不完整序列还原为 U+FFFD。
 */
export function safeDecodeURIComponent(s) {
  try {
    return replaceLoneSurrogates(decodeURIComponent(s));
  } catch {
    const decoder = new TextDecoder("utf-8", { fatal: false });
    let out = "";
    let bytes = [];
    const flush = () => {
      if (bytes.length > 0) {
        out += replaceLoneSurrogates(decoder.decode(Uint8Array.from(bytes)));
        bytes = [];
      }
    };
    for (let i = 0; i < s.length; i++) {
      const ch = s[i];
      if (ch === "%" && HEX.test(s.slice(i + 1, i + 3))) {
        bytes.push(parseInt(s.slice(i + 1, i + 3), 16));
        i += 2;
      } else {
        flush();
        out += ch;
      }
    }
    flush();
    return out;
  }
}

/**
 * 仅用字符串解析从 URL 提取路径分段：
 * 剥离 scheme、authority（用户名/口令、主机、端口）、查询参数与片段；
 * 反斜杠统一为正斜杠；逐段百分号解码并清洗控制字符。
 */
export function extractPathSegments(url) {
  if (typeof url !== "string") {
    throw new TypeError("sourceUrl 必须是字符串");
  }
  let rest = url.trim();

  const schemeMatch = rest.match(/^[A-Za-z][A-Za-z0-9+.-]*:\/\//);
  if (schemeMatch) {
    rest = rest.slice(schemeMatch[0].length);
    const cut = rest.search(/[?#]/);
    if (cut !== -1) rest = rest.slice(0, cut);
    // authority（userinfo@host:port）整体丢弃，只保留第一个 "/" 之后的路径
    const slashAt = rest.indexOf("/");
    rest = slashAt === -1 ? "" : rest.slice(slashAt + 1);
  } else {
    const cut = rest.search(/[?#]/);
    if (cut !== -1) rest = rest.slice(0, cut);
  }

  rest = rest.replace(/\\/g, "/");

  return rest
    .split("/")
    .filter((seg) => seg.length > 0)
    .map(safeDecodeURIComponent)
    .map((seg) => seg.replace(CONTROL_CHAR_RE, "").replace(/[\\/]/g, "_"))
    .filter((seg) => seg.length > 0);
}

/**
 * 公开稿号 = 路径末段（文件名），查询参数与目录前缀不进入结果。
 */
export function toPublicManuscriptId(url) {
  const segments = extractPathSegments(url);
  if (segments.length === 0) {
    throw new Error("无法从 URL 提取公开稿号：路径为空");
  }
  return segments[segments.length - 1];
}

/**
 * 唯一定位键：卷别 + 公开稿号 + 行 + 列。
 * 使用 U+001F 单元分隔符拼接，避免普通字符碰撞。
 */
export function buildLocationKey({ volume, publicId, row, column }) {
  return [volume, publicId, String(row), String(column)].join("\u001f");
}

/** 统计 needle 在文本中的出现次数（空 token 计 0）。 */
export function countOccurrences(haystack, needle) {
  if (!needle) return 0;
  let count = 0;
  let pos = 0;
  while (true) {
    const found = haystack.indexOf(needle, pos);
    if (found === -1) break;
    count++;
    pos = found + needle.length;
  }
  return count;
}

/**
 * 对外发文本做最小化审计：每个敏感 token 的出现次数必须为 0。
 */
export function auditMinimization(publicText, sensitiveTokens) {
  const text =
    typeof publicText === "string" ? publicText : JSON.stringify(publicText);
  const findings = [];
  for (const raw of sensitiveTokens) {
    const token = String(raw ?? "").trim();
    if (!token) continue;
    const count = countOccurrences(text, token);
    if (count > 0) findings.push({ token, count });
  }
  return {
    pass: findings.length === 0,
    findings,
    tokensChecked: sensitiveTokens.filter((t) => String(t ?? "").trim()).length,
  };
}
