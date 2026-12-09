// =============================================================================
// ruby/render-dom.js —— 把排版计划渲染为真实 DOM（原生 <ruby>/<rt> 注音排版）
// 普通文本一律使用 TextNode；读音写入 <rt>.textContent，从 API 层面避免注入。
// =============================================================================

/**
 * 将 plan 渲染进 container。
 * 整词授权：一个 <ruby>复词<rt>整词读音</rt></ruby>，注音跟随完整词。
 * 分读授权：每个单字各一个 <ruby>字<rt>单字读音</rt></ruby>，各跟各字。
 */
export function renderPlanToDom(container, plan) {
  if (!container) throw new Error('renderPlanToDom 缺少容器');
  container.replaceChildren();

  if (!plan || !plan.ok) {
    const p = document.createElement('p');
    p.className = 'render-error';
    p.textContent =
      '排版计划校验未通过，已停止渲染与导出：' +
      (plan?.errors ?? []).map((e) => `[${e.code}] ${e.message}`).join('；');
    container.appendChild(p);
    return;
  }

  for (const paragraph of plan.paragraphs) {
    const p = document.createElement('p');
    p.lang = 'ja';

    for (const segment of paragraph.segments) {
      if (segment.kind === 'text') {
        p.appendChild(document.createTextNode(segment.text));
        continue;
      }

      // segment.kind === 'ruby'：units 的顺序就是排版顺序
      for (const unit of segment.units) {
        const ruby = document.createElement('ruby');
        ruby.className = `ruby ruby--${unit.role === 'whole' ? 'whole' : 'split'}`;
        ruby.dataset.occ = segment.occ; // 仅用于页面核验/校对定位，不进入下载片段
        ruby.dataset.mode = segment.mode;
        if (unit.charIndex !== null && unit.charIndex !== undefined) {
          ruby.dataset.charIndex = String(unit.charIndex);
        }

        ruby.appendChild(document.createTextNode(unit.surface));
        const rt = document.createElement('rt');
        rt.textContent = unit.reading;
        ruby.appendChild(rt);

        p.appendChild(ruby);
      }
    }

    container.appendChild(p);
  }
}

/** 统计容器内元素数（不含容器自身）。 */
export function countDescendantElements(container) {
  return container ? container.querySelectorAll('*').length : 0;
}
