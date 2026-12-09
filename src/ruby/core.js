// =============================================================================
// ruby/core.js —— 与 DOM 无关的核心逻辑
// 浏览器（src/app.js、tests/browser-runner.js）与 Node 测试（tests/core.test.mjs）
// 共用本模块，保证“测试验证的逻辑”就是“页面运行的逻辑”。
//
// 数据流：
//   合成数据(data) -> buildPlan(校验 + 仅按公开授权解析读音) -> 排版计划(plan)
//                 -> renderPlanToDom（真实 DOM 原生 ruby 排版）
//                 -> planToPlainText / planToHtmlFragment（下载片段，只含计划内公开读音）
//
// 关键防御性设计：内部音表中的 altReadings / internalNote / internalCanaries
// 永远不会被 buildPlan 读取进计划；导出物由计划序列化生成，结构上不可能夹带内部字段。
// =============================================================================

export const RUBY_CAP_ELEMENTS = 128; // 题面：浏览器完成排版后最多 128 个元素

/** HTML 文本转义：普通文本片段一律走文本节点 / 转义，绝不解释为标记。 */
export function escapeHtml(value) {
  return String(value)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

function isValidReading(reading) {
  return (
    typeof reading === 'string' &&
    reading.trim().length > 0 &&
    !/[()（）\s]/.test(reading) // 读音中不得含括号或空白，保证“一条读音一个半角括号组”无歧义
  );
}

function makeError(code, message, extra = {}) {
  return { code, message, ...extra };
}

/**
 * 依据数据与公开授权构建排版计划。
 * 任何结构性错误都收集到 errors 中；ok=false 时调用方必须停止渲染/导出。
 */
export function buildPlan(data) {
  const errors = [];
  const warnings = [];

  if (!data || typeof data !== 'object') {
    return {
      ok: false,
      errors: [makeError('BAD_DATA', '输入数据为空或不是对象')],
      warnings,
      paragraphs: [],
      stats: emptyStats()
    };
  }

  const table = data.internalTable && typeof data.internalTable === 'object' ? data.internalTable : {};
  const excerpt = Array.isArray(data.excerpt) ? data.excerpt : null;
  const grants = Array.isArray(data.grants) ? data.grants : [];

  if (!excerpt) errors.push(makeError('BAD_EXCERPT', 'excerpt 必须是段落数组'));

  // 授权按出现位置建立索引，并检查授权本身的重复 / 非法模式。
  const grantById = new Map();
  for (const grant of grants) {
    if (!grant || typeof grant !== 'object') {
      errors.push(makeError('GRANT_BAD', '存在不是对象的授权记录'));
      continue;
    }
    const occ = grant.occ;
    if (typeof occ !== 'string' || occ.length === 0) {
      errors.push(makeError('GRANT_BAD_OCC', '授权记录缺少有效的出现位置 occ'));
      continue;
    }
    if (grantById.has(occ)) {
      errors.push(makeError('GRANT_DUPLICATE', `出现位置 ${occ} 存在多条授权`, { occ }));
    }
    if (grant.mode !== 'whole' && grant.mode !== 'split') {
      errors.push(makeError('GRANT_BAD_MODE', `位置 ${occ} 的授权模式只能是 whole 或 split`, { occ }));
    }
    grantById.set(occ, grant);
  }

  const seenOcc = new Set();
  const paragraphs = [];
  let occurrences = 0;
  let wholeCount = 0;
  let splitCount = 0;
  let readingUnits = 0;

  if (excerpt) {
    excerpt.forEach((rawParagraph, pi) => {
      if (!Array.isArray(rawParagraph)) {
        errors.push(makeError('PARAGRAPH_NOT_ARRAY', `第 ${pi + 1} 段不是片段数组`, { paragraph: pi }));
        paragraphs.push({ segments: [] });
        return;
      }

      const segments = [];
      rawParagraph.forEach((seg, si) => {
        if (!seg || typeof seg !== 'object') {
          errors.push(makeError('BAD_SEGMENT', `第 ${pi + 1} 段第 ${si + 1} 个片段无效`));
          return;
        }

        if (seg.kind === 'text') {
          if (typeof seg.text !== 'string') {
            errors.push(makeError('TEXT_NOT_STRING', `第 ${pi + 1} 段第 ${si + 1} 个文本片段的 text 不是字符串`));
          }
          segments.push({ kind: 'text', text: typeof seg.text === 'string' ? seg.text : String(seg.text ?? '') });
          return;
        }

        if (seg.kind !== 'word') {
          errors.push(makeError('UNKNOWN_SEGMENT_KIND', `未知片段类型：${String(seg.kind)}`));
          return;
        }

        // —— word 片段：一个复词出现位置 ——
        occurrences += 1;
        const occ = seg.occ;
        const key = seg.key;

        if (typeof occ !== 'string' || occ.length === 0) {
          errors.push(makeError('WORD_BAD_OCC', `第 ${pi + 1} 段第 ${si + 1} 个复词缺少 occ`));
        } else if (seenOcc.has(occ)) {
          errors.push(makeError('OCC_DUPLICATE', `出现位置 ${occ} 在节选中重复`, { occ }));
        } else {
          seenOcc.add(occ);
        }

        const grant = typeof occ === 'string' ? grantById.get(occ) : undefined;
        if (typeof occ === 'string' && !grant) {
          errors.push(makeError('OCC_WITHOUT_GRANT', `复词位置 ${occ} 没有对应的公开授权`, { occ }));
        }

        const entry = typeof key === 'string' ? table[key] : undefined;
        if (!entry) {
          errors.push(makeError('TABLE_MISSING_KEY', `内部音表中找不到复词键 ${String(key)}`, { occ, key }));
        } else if (typeof entry.surface !== 'string' || entry.surface.length === 0) {
          errors.push(makeError('TABLE_BAD_SURFACE', `音表条目 ${String(key)} 缺少 surface`, { key }));
        }

        const mode = grant?.mode;
        const resolved = resolveUnits({ occ, key, entry, mode, errors });

        if (resolved.units) {
          segments.push({
            kind: 'ruby',
            occ,
            key,
            surface: entry?.surface ?? '',
            mode,
            units: resolved.units
          });
          readingUnits += resolved.units.length;
          if (mode === 'whole') wholeCount += 1;
          if (mode === 'split') splitCount += 1;
        } else if (entry?.surface) {
          // 解析失败时退化为纯文本原字（不附加任何注音），并由 ok=false 阻止导出。
          segments.push({ kind: 'text', text: entry.surface });
        }
      });

      paragraphs.push({ segments });
    });
  }

  // 授权了但节选里根本没有该位置：说明授权清单与正文不一致。
  for (const occ of grantById.keys()) {
    if (!seenOcc.has(occ)) {
      errors.push(makeError('GRANT_WITHOUT_OCC', `授权位置 ${occ} 在节选中不存在`, { occ }));
    }
  }

  const stats = {
    paragraphs: paragraphs.length,
    occurrences,
    whole: wholeCount,
    split: splitCount,
    readingUnits,
    rubyTags: readingUnits, // 每个读音单元对应一个 <ruby>
    rtTags: readingUnits,  // 每个读音单元对应一个 <rt>
    annotatedElements: readingUnits * 2,
    // 真实渲染容器内的后代元素数：每段一个 <p>，每个读音单元一个 <ruby>+<rt>。
    readerDescendantElements: paragraphs.length + readingUnits * 2,
    cap: RUBY_CAP_ELEMENTS,
    withinCap: paragraphs.length + readingUnits * 2 <= RUBY_CAP_ELEMENTS
  };

  return { ok: errors.length === 0, errors, warnings, paragraphs, stats };
}

function emptyStats() {
  return {
    paragraphs: 0, occurrences: 0, whole: 0, split: 0, readingUnits: 0,
    rubyTags: 0, rtTags: 0, annotatedElements: 0,
    readerDescendantElements: 0, cap: RUBY_CAP_ELEMENTS, withinCap: true
  };
}

/** 按授权模式把音表条目解析成最终注音单元；任何不一致都记错误且不产出单元。 */
function resolveUnits({ occ, key, entry, mode, errors }) {
  if (!entry || !mode) return { units: null };

  if (mode === 'whole') {
    const reading = entry.whole;
    if (!isValidReading(reading)) {
      errors.push(makeError('READING_INVALID', `位置 ${occ}（${key}）的整词读音无效`, { occ, key }));
      return { units: null };
    }
    return {
      units: [{ surface: entry.surface, reading, role: 'whole', charIndex: null }]
    };
  }

  // split：两个单字各跟各字；逐字核对音表 chars 与 surface 一致。
  const chars = Array.isArray(entry.chars) ? entry.chars : null;
  if (!chars || chars.length !== entry.surface.length) {
    errors.push(makeError('SPLIT_CHARS_LENGTH', `位置 ${occ}（${key}）分读单字读音数量与复词字数不一致`, { occ, key }));
    return { units: null };
  }

  const units = [];
  let valid = true;
  Array.from(entry.surface).forEach((ch, i) => {
    const item = chars[i];
    if (!item || typeof item !== 'object' || item.char !== ch) {
      errors.push(makeError('CHAR_MISMATCH', `位置 ${occ}（${key}）第 ${i + 1} 个字与单字音表不一致`, { occ, key }));
      valid = false;
      return;
    }
    if (!isValidReading(item.reading)) {
      errors.push(makeError('READING_INVALID', `位置 ${occ}（${key}）“${ch}”的单字读音无效`, { occ, key }));
      valid = false;
      return;
    }
    units.push({ surface: ch, reading: item.reading, role: 'split-char', charIndex: i });
  });

  return valid ? { units } : { units: null };
}

/** 纯文本导出：每个公开读音只出现一次，且统一用半角括号包裹，如 生物(せいぶつ)、生(せい)物(ぶつ)。 */
export function planToPlainText(plan) {
  if (!plan || !plan.ok) throw new Error('排版计划校验未通过，不能生成公开纯文本');
  return plan.paragraphs
    .map((paragraph) => paragraph.segments.map(segmentToPlainText).join(''))
    .join('\n');
}

function segmentToPlainText(segment) {
  if (segment.kind === 'text') return segment.text;
  if (segment.kind === 'ruby') {
    return segment.units.map((unit) => `${unit.surface}(${unit.reading})`).join('');
  }
  return '';
}

/** 单个复词位置的原生 ruby 标记：整词一个 ruby；分读每字一个 ruby。 */
export function planUnitToHtml(segment) {
  if (!segment || segment.kind !== 'ruby') return '';
  return segment.units
    .map((unit) => {
      const modifier = unit.role === 'whole' ? 'whole' : 'split';
      return (
        `<ruby class="ruby ruby--${modifier}">` +
        `${escapeHtml(unit.surface)}<rt>${escapeHtml(unit.reading)}</rt></ruby>`
      );
    })
    .join('');
}

/**
 * 下载用 HTML 片段（不是完整页面，也不含任何脚本 / 样式 / 内部数据）。
 * 结构与浏览器中 #reader 的真实排版一一对应（仅根节点标签不同：div#reader -> section）。
 */
export function planToHtmlFragment(plan) {
  if (!plan || !plan.ok) throw new Error('排版计划校验未通过，不能生成下载片段');
  const paragraphsHtml = plan.paragraphs
    .map((paragraph) => {
      const inner = paragraph.segments
        .map((segment) => (segment.kind === 'text' ? escapeHtml(segment.text) : planUnitToHtml(segment)))
        .join('');
      return `<p>${inner}</p>`;
    })
    .join('\n');
  return `<section class="ruby-reader-snippet" lang="ja">\n${paragraphsHtml}\n</section>\n`;
}

/** 统计 HTML 字符串中的开标签元素数量（用于 128 元素上限的字符串级核验）。 */
export function countOpeningTags(html) {
  const tagRe = /<\/?([a-zA-Z][a-zA-Z0-9-]*)(?:\s[^<>]*?)?\s*\/?>/g;
  let count = 0;
  let match;
  while ((match = tagRe.exec(html)) !== null) {
    if (!match[0].startsWith('</') && !match[0].endsWith('/>')) count += 1;
  }
  return count;
}

/** 提取纯文本中所有半角括号组内的读音（按出现顺序）。 */
export function extractParenthesizedReadings(text) {
  const readings = [];
  const re = /\(([^()（）]*)\)/g;
  let match;
  while ((match = re.exec(text)) !== null) readings.push(match[1]);
  return readings;
}

/** 生成两个可下载载荷；文件名固定且不含任何个人信息。 */
export function buildExportPayloads(plan) {
  if (!plan || !plan.ok) throw new Error('存在校验错误，已阻止导出');
  const htmlContent = planToHtmlFragment(plan);
  const txtContent = planToPlainText(plan);
  return {
    html: {
      filename: 'japanese-reader-ruby-fragment.html',
      content: htmlContent,
      mime: 'text/html;charset=utf-8'
    },
    txt: {
      filename: 'japanese-reader-plain.txt',
      content: txtContent,
      mime: 'text/plain;charset=utf-8'
    }
  };
}

/**
 * 收集“仅内部可用、绝不能进入公开导出”的字符串：
 * 所有 altReadings、internalNote、internalCanaries，以及音表键名。
 * 注意：被授权的 whole / chars 读音本身在音表与计划中都存在，不在此列——
 * 它们是否出现、以何种结构出现，由逐位置的结构断言负责。
 */
export function collectInternalOnlyStrings(data) {
  const forbidden = new Set();
  const table = data?.internalTable ?? {};
  for (const [key, entry] of Object.entries(table)) {
    forbidden.add(key);
    if (entry && typeof entry === 'object') {
      for (const alt of entry.altReadings ?? []) forbidden.add(String(alt));
      if (typeof entry.internalNote === 'string') forbidden.add(entry.internalNote);
    }
  }
  const canaries = data?.internalCanaries ?? {};
  for (const value of Object.values(canaries)) {
    if (typeof value === 'string') forbidden.add(value);
  }
  return [...forbidden].filter((s) => s.length > 0);
}
