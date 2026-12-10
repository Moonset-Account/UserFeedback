// 校样正文与校验器的唯一生成源。
// 每版正文固定 256 字节（UTF-8），正文完全由语言 + 版本决定。

export const BODY_BYTES = 256;

export const LANGUAGES = {
  zh: {
    id: 'zh',
    label: '中文',
    tag: 'zh-CN',
  },
  ja: {
    id: 'ja',
    label: '日本語',
    tag: 'ja-JP',
  },
};

const encoder = new TextEncoder();

export function byteLength(text) {
  return encoder.encode(text).length;
}

const BASE_TEXT = {
  zh: (version) =>
    `中文校样（完整正文）\n版本：v${version}\n本地址按阅读语言返回中文或日文校样；每版正文固定 ${BODY_BYTES} 字节。\n`,
  ja: (version) =>
    `日本語校正（完全な本文）\n版：v${version}\n同じURLでも閲覧言語に応じて中国語または日本語の校正を返します。各版の本文は${BODY_BYTES}バイトです。\n`,
};

// 补齐用的中性句：重复到接近边界，再用单字节空格补最后几个字节。
const FILLER = {
  zh: '校样行用于占位与排版核对。',
  ja: '校正行は余白の確認用です。',
};

function assertLanguage(lang) {
  if (!Object.hasOwn(LANGUAGES, lang)) {
    throw new Error(`未知语言: ${String(lang)}`);
  }
}

// 生成恰好 256 字节的完整正文：
// 头部含语言、版本；正文用中性句重复填满，最后以单字节空格补齐。
export function buildBody(lang, version) {
  assertLanguage(lang);
  if (!Number.isInteger(version) || version < 1) {
    throw new Error(`版本必须是正整数: ${String(version)}`);
  }
  const head = BASE_TEXT[lang](version);
  const filler = FILLER[lang];
  const fillerBytes = byteLength(filler);
  const headBytes = byteLength(head);
  if (headBytes > BODY_BYTES) {
    throw new Error(`正文模板超过 ${BODY_BYTES} 字节: ${headBytes}`);
  }
  const repetitions = Math.floor((BODY_BYTES - headBytes) / fillerBytes);
  const body = head + filler.repeat(repetitions);
  const remainder = BODY_BYTES - byteLength(body);
  return body + ' '.repeat(remainder);
}

// 强校验器按“语言 + 版本”区分，保证跨语言不会误判为未变。
export function etagFor(lang, version) {
  assertLanguage(lang);
  return `"proof-${lang}-v${version}"`;
}

// 解析 If-None-Match（支持逗号列表、W/ 前缀、*）。
export function matchesIfNoneMatch(headerValue, etag) {
  if (!headerValue) return false;
  const items = headerValue.split(',').map((part) => part.trim());
  if (items.includes('*')) return true;
  return items.some((item) => item.replace(/^W\//, '') === etag);
}
