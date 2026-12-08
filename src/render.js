// src/render.js
// DOM 渲染模块：只通过 createElement + textContent 生成节点，
// 不使用 innerHTML / insertAdjacentHTML，数据中的标记不会被当作 HTML 解析。

function el(tag, opts = {}) {
  const node = document.createElement(tag);
  if (opts.className) node.className = opts.className;
  if (opts.text !== undefined) node.textContent = opts.text;
  if (attrs(opts.attrs)) {
    for (const [key, value] of Object.entries(opts.attrs)) {
      // 仅允许 href(# 开头的页内锚点) 与 id，杜绝 javascript: 等协议。
      if (key === 'href') {
        if (typeof value === 'string' && value.startsWith('#')) node.setAttribute('href', value);
      } else if (key === 'id' || key === 'aria-label') {
        node.setAttribute(key, String(value));
      }
    }
  }
  return node;
}

function attrs(a) { return a && typeof a === 'object'; }

// 正文引用锚点 id：cite-fn-3-2 表示脚注 fn-3 在正文中的第 2 处引用。
export function citeAnchorId(footnoteId, nth) {
  return `cite-${footnoteId}-${nth}`;
}
export function footnoteAnchorId(footnoteId) {
  return `footnote-${footnoteId}`;
}

export function renderPublicView(exportDoc, root) {
  root.replaceChildren();

  const article = el('article', { className: 'public-doc' });
  article.appendChild(el('h2', { text: '公开导出（浏览器内核验）' }));

  // ---- 正文：引用准确落到对应脚注 ----
  const body = el('section', { className: 'body' });
  body.appendChild(el('h3', { text: '正文' }));
  const counters = new Map();

  for (const para of exportDoc.paragraphs) {
    const p = el('p', { attrs: { id: `para-${para.id}` } });
    for (const seg of para.segments) {
      if (seg.type === 'text') {
        p.appendChild(el('span', { text: seg.text }));
      } else {
        const nth = (counters.get(seg.footnoteId) || 0) + 1;
        counters.set(seg.footnoteId, nth);
        const link = el('a', {
          className: 'cite',
          text: `[${seg.footnoteId}]`,
          attrs: {
            href: `#${footnoteAnchorId(seg.footnoteId)}`,
            id: citeAnchorId(seg.footnoteId, nth),
            'aria-label': `跳转到脚注 ${seg.footnoteId}`,
          },
        });
        p.appendChild(link);
      }
    }
    body.appendChild(p);
  }
  article.appendChild(body);

  // ---- 脚注区：获准链每条仅一次 ----
  const notes = el('section', { className: 'footnotes' });
  notes.appendChild(el('h3', { text: `脚注（获准链 ${exportDoc.footnotes.length} 条，各保留一次）` }));
  const ol = el('ol');

  for (const fn of exportDoc.footnotes) {
    const li = el('li', { attrs: { id: footnoteAnchorId(fn.id) } });
    // 回指正文：引用多处时给出全部回跳入口。
    const back = el('a', {
      className: 'backlink',
      text: fn.citations.length > 1 ? `↩ 返回正文(${fn.citations.length}处)` : '↩ 返回正文',
      attrs: {
        href: `#${citeAnchorId(fn.id, 1)}`,
        'aria-label': `从脚注 ${fn.id} 返回正文`,
      },
    });
    li.appendChild(el('span', { className: 'fn-id', text: `${fn.id} ` }));
    li.appendChild(el('span', { className: 'fn-body', text: fn.body }));
    li.appendChild(document.createTextNode(' '));
    li.appendChild(back);

    // 脚注间的获准引用同样是可点击页内锚点；已被剔除的目标不渲染链接。
    if (fn.refs.length > 0) {
      const refLine = el('div', { className: 'fn-refs' });
      refLine.appendChild(el('span', { text: '另见: ' }));
      fn.refs.forEach((ref, idx) => {
        if (idx > 0) refLine.appendChild(document.createTextNode('，'));
        refLine.appendChild(el('a', {
          text: `[${ref}]`,
          attrs: { href: `#${footnoteAnchorId(ref)}`, 'aria-label': `跳转到脚注 ${ref}` },
        }));
      });
      li.appendChild(refLine);
    }
    ol.appendChild(li);
  }
  notes.appendChild(ol);
  article.appendChild(notes);
  root.appendChild(article);
}

export function renderAuditPanel(analysis, summaryInfo, root) {
  root.replaceChildren();
  const panel = el('section', { className: 'audit' });
  panel.appendChild(el('h2', { text: '裁剪审计（数据最小化）' }));

  const rows = [
    ['正文根引用', analysis.roots.join(', ') || '（无）'],
    ['获准链脚注（去重保序）', analysis.reachablePublic.join(' → ') || '（无）'],
    ['不可达脚注已剔除', `${analysis.excluded.length} 条: ${analysis.excluded.join(', ')}`],
    ['获准链触达的未公开脚注（已拦截）', analysis.blockedPrivate.join(', ') || '（无）'],
    ['悬空引用目标', analysis.missingTargets.join(', ') || '（无）'],
  ];
  const table = el('table');
  for (const [k, v] of rows) {
    const tr = el('tr');
    tr.appendChild(el('th', { text: k }));
    tr.appendChild(el('td', { text: v }));
    table.appendChild(tr);
  }
  panel.appendChild(table);

  const badge = el('p', {
    className: summaryInfo.withinLimit ? 'ok' : 'bad',
    text: summaryInfo.withinLimit
      ? `摘要 UTF-8 = ${summaryInfo.bytes} 字节 < ${summaryInfo.limit} 字节（2 KiB）✓`
      : `摘要 UTF-8 = ${summaryInfo.bytes} 字节，超出 ${summaryInfo.limit} 字节上限 ✗`,
  });
  panel.appendChild(badge);

  if (analysis.warnings.length > 0) {
    panel.appendChild(el('h3', { text: '防御性告警（畸形输入已被忽略/跳过）' }));
    const ul = el('ul');
    for (const w of analysis.warnings) ul.appendChild(el('li', { text: w }));
    panel.appendChild(ul);
  }
  root.appendChild(panel);
}

export function renderSummary(summaryInfo, root) {
  root.replaceChildren();
  const section = el('section', { className: 'summary' });
  section.appendChild(el('h2', { text: '公开摘要（不含任何脚注正文）' }));
  const pre = el('pre', { text: summaryInfo.summary });
  section.appendChild(pre);
  section.appendChild(el('p', {
    className: summaryInfo.withinLimit ? 'ok' : 'bad',
    text: `UTF-8 字节数: ${summaryInfo.bytes} / ${summaryInfo.limit}（多字节字符按真实 UTF-8 计量）`,
  }));
  root.appendChild(section);
}
