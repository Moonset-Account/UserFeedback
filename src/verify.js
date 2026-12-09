/**
 * 回放核验（纯逻辑，Node CLI / node:test / 浏览器共用）。
 *
 * 三个零指标的口径：
 *  - misdirected（错指）：引擎解析结果与 test/expectations.json 中的原业务目标不一致；
 *  - brokenClickable（失效的可点击链接）：公开模型中每个 <a href> 的文件与片段，
 *    必须能在“实际序列化产物”的 HTML id 集合中按浏览器片段规则命中；
 *  - internalAddressResidue（内部地址残留）：生成的全部公开文件文本中，
 *    不得出现任何被裁章节的原始地址，也不得出现绝对内部地址 / IP:端口 / 内部令牌形态。
 */

import { decodePercentTolerant, repairExport } from './anchor-repair.js';

/** 从渲染后的 HTML 文本中提取全部 id="..."（与浏览器解析 id 属性一致的朴素口径）。 */
export function extractHtmlIds(html) {
  const ids = new Set();
  for (const m of String(html ?? '').matchAll(/\bid="([^"]*)"/g)) ids.add(m[1]);
  return ids;
}

/** 按浏览器片段匹配规则解码 href 中的片段（百分号解码一次容错即可，产物由我们编码）。 */
export function fragmentToId(fragmentEncoded) {
  return decodePercentTolerant(fragmentEncoded);
}

/**
 * 校验公开目录里的全部可点击链接是否在实际产物中有效。
 * 返回 { total, broken: [{no, href, reason}] }。
 */
export function checkPublicLinks(tocItems, files) {
  const fileByPath = new Map(files.map((f) => [f.path, f.content]));
  const idCache = new Map();
  const broken = [];
  let total = 0;

  for (const item of tocItems) {
    if (item.kind !== 'link' || !item.href) continue;
    total += 1;
    const hashAt = item.href.indexOf('#');
    const filePath = hashAt >= 0 ? item.href.slice(0, hashAt) : item.href;
    const fragEncoded = hashAt >= 0 ? item.href.slice(hashAt + 1) : '';
    // 公开目录位于 dist/public/index.html，链接前缀 documents/ 相对它。
    const artifactPath = filePath.startsWith('documents/') ? filePath : `documents/${filePath}`;
    const html = fileByPath.get(artifactPath);
    if (html === undefined) {
      broken.push({ no: item.no, href: item.href, reason: `目标文件不在公开产物中: ${artifactPath}` });
      continue;
    }
    if (!idCache.has(artifactPath)) idCache.set(artifactPath, extractHtmlIds(html));
    const ids = idCache.get(artifactPath);
    const wantedId = fragmentToId(fragEncoded);
    if (!ids.has(wantedId)) {
      broken.push({ no: item.no, href: item.href, reason: `片段 ${wantedId} 在 ${artifactPath} 中无对应 id` });
    }
  }
  return { total, broken };
}

/**
 * 内部地址残留扫描。
 * @param {Array<{path:string,content:string}>} files 公开产物文件
 * @param {object} bundle 原始样例导出（用于取被裁条目原始地址作为精确禁用串）
 */
export function scanResidue(files, bundle) {
  const cutAddresses = (bundle.toc ?? [])
    .filter((e) => e.cutSectionId && typeof e.rawHref === 'string')
    .map((e) => ({ no: e.no, address: e.rawHref }));

  // 通用“内部地址形态”规则：绝对 scheme URL、IPv4:端口、内部令牌、本机用户目录。
  const patterns = [
    { rule: 'absolute-url', re: /(?:https?|file|feishu|ftp|internal):\/\/[^\s"'<>）)\]]+/gi },
    { rule: 'ipv4-endpoint', re: /\b\d{1,3}(?:\.\d{1,3}){3}(?::\d{2,5})?\b/g },
    { rule: 'internal-token', re: /\b(?:DOC-TOKEN|SYN-TOKEN|HR-SECRET|DOCTOKEN)[-_A-Z0-9]*/g },
    { rule: 'local-user-path', re: /\/Users\/[^\s"'<>]+/g },
  ];

  const findings = [];
  let count = 0;
  for (const file of files) {
    const text = file.content ?? '';
    for (const { no, address } of cutAddresses) {
      if (address && text.includes(address)) {
        const occurrences = text.split(address).length - 1;
        count += occurrences;
        findings.push({ file: file.path, rule: 'cut-raw-address', no, value: address, occurrences });
      }
    }
    for (const { rule, re } of patterns) {
      re.lastIndex = 0;
      const matches = [...text.matchAll(re)];
      // 公开产物自身允许出现的唯一 URL 形态：无（链接均为相对路径）。
      for (const m of matches) {
        count += 1;
        findings.push({ file: file.path, rule, value: m[0], occurrences: 1 });
      }
    }
  }
  return { count, findings, cutAddresses };
}

/**
 * 完整回放：修复 + 对照预期 + 链接有效性 + 残留扫描。
 * expectations: [{ no, kind:'link', docId, blockId } | { no, kind:'cut', cutSectionId }]
 */
export function verifyExport(bundle, expectations) {
  const repaired = repairExport(bundle);
  const expByNo = new Map((expectations ?? []).map((e) => [e.no, e]));

  const rows = (bundle.toc ?? []).map((entry) => {
    const result = repaired.results.get(entry.no);
    const expected = expByNo.get(entry.no) ?? null;
    let match = false;
    let mismatchReason = null;

    if (!expected) {
      mismatchReason = '缺少预期目标（test/expectations.json）';
    } else if (expected.kind === 'cut') {
      match = result?.status === 'cut' && result.cutSectionId === expected.cutSectionId;
      if (!match) mismatchReason = `预期裁撤 ${expected.cutSectionId}，实际 ${result?.status}/${result?.cutSectionId ?? '-'}`;
    } else {
      match =
        result?.status === 'linked' &&
        result.docId === expected.docId &&
        result.target?.blockId === expected.blockId;
      if (!match) {
        mismatchReason = `预期 ${expected.docId}/${expected.blockId}，实际 ${result?.status} ${result?.docId ?? '-'}/${result?.target?.blockId ?? '-'}`;
      }
    }

    const publicItem = repaired.tocItems.find((i) => i.no === entry.no) ?? null;
    return {
      no: entry.no,
      text: entry.text,
      groupDocId: entry.groupDocId,
      tags: entry.tags ?? [],
      rawHref: entry.rawHref,
      status: result?.status ?? 'missing-result',
      scopeBy: result?.scopeBy ?? null,
      matchedBy: result?.matchedBy ?? null,
      diagnostics: result?.diagnostics ?? [],
      resolvedTarget: result?.target ?? null,
      publicHref: publicItem?.href ?? null,
      expected,
      match,
      mismatchReason,
    };
  });

  const misdirected = rows.filter((r) => !r.match).length;
  const linkCheck = checkPublicLinks(repaired.tocItems, repaired.files);
  const residue = scanResidue(repaired.files, bundle);

  const totals = {
    entries: rows.length,
    linked: repaired.tocItems.filter((i) => i.kind === 'link').length,
    cut: repaired.tocItems.filter((i) => i.kind === 'text').length,
    misdirected,
    brokenClickable: linkCheck.broken.length,
    internalAddressResidue: residue.count,
  };

  return { rows, totals, linkCheck, residue, repaired };
}
