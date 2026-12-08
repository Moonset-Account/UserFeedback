/*
 * merger.js — 惰性表单片段合并核心（纯逻辑，零依赖，可同时在浏览器与 Node 16+ 运行）
 *
 * 背景：多个供应商的表单片段都把自己的首个字段命名为 q。若原样拼接，
 * 多个 input 共用同一个 id，浏览器只会把 <label for> 关联到文档中的第一个
 * 同 id 元素，于是点击后半页标签，焦点跳到前一份表单。
 *
 * 本模块只处理“片段描述对象”，不触碰真实 DOM，因此可被 Node 单测直接调用；
 * 浏览器侧的 HTML 解析见 renderer.js 的 parseFragment。
 *
 * 数据最小化：片段中的私有校验备注（data-private / .private-note）一律剥离，
 * 绝不进入公开预览；并在结果中报告被剥离的条数，便于核验。
 */

/**
 * 将原始 id/name 重写为带作用域的全局唯一标识。
 * 仅保留字母、数字、下划线、连字符；其余字符归一化为连字符，防止注入式命名。
 * @param {string} rawId
 * @param {string} scope
 * @param {number} pageIndex 片段所在页码（0 起），用于跨页唯一
 * @returns {string}
 */
export function scopeId(rawId, scope, pageIndex) {
  const safe = String(rawId).replace(/[^A-Za-z0-9_-]+/g, '-');
  return `p${pageIndex}-${scope}-${safe}`;
}

/**
 * 合并一组表单片段描述对象。
 * @param {Array<{id:string, html?:string, fields:Array<{name:string,id:string,type:string,label:string,required?:boolean}>, helpNotes:Array<{order:number,text:string}>, privateNotes:Array<{text:string}>}>} fragments
 * @param {{pageSize?:number}} [options]
 * @returns {{
 *   pages: Array<{pageIndex:number, fragments: object[]}>,
 *   totalFragments:number,
 *   droppedPrivateNotes:number,
 *   allControlIds:string[],
 *   allControlNames:string[],
 *   warnings:string[]
 * }}
 */
export function mergeFragments(fragments, options = {}) {
  const pageSize = options.pageSize && options.pageSize > 0 ? options.pageSize : fragments.length;
  const warnings = [];
  const dropped = { count: 0 };

  const bound = fragments.map((frag, index) => {
    const pageIndex = Math.floor(index / pageSize);
    const seenIds = new Set();

    const fields = frag.fields.map((field) => {
      if (!field || !field.id) {
        throw new Error(`片段 #${index}（${frag && frag.id}）存在缺少 id 的字段`);
      }
      const newId = scopeId(field.id, frag.id, pageIndex);
      if (seenIds.has(newId)) {
        throw new Error(`片段 ${frag.id} 内部重写后 id 仍冲突：${newId}`);
      }
      seenIds.add(newId);
      return {
        ...field,
        originalId: field.id,
        originalName: field.name,
        id: newId,
        // name 同样做作用域化，保证同页/跨页所有公开控件命名唯一，
        // 表单提交时不会出现多个 q 互相覆盖。
        name: scopeId(field.name || field.id, frag.id, pageIndex),
        labelFor: newId
      };
    });

    // 私有备注在数据层就被丢弃，渲染层拿不到这些字符串。
    const privateCount = Array.isArray(frag.privateNotes) ? frag.privateNotes.length : 0;
    dropped.count += privateCount;
    if (privateCount > 0) {
      warnings.push(`片段 ${frag.id} 的 ${privateCount} 条私有校验备注已剥离，不进入公开预览`);
    }

    // 两个辅助说明：按 order 升序保持供应商给出的先后顺序，仅保留公开文本。
    const helpNotes = (frag.helpNotes || [])
      .slice()
      .sort((a, b) => a.order - b.order)
      .map((note) => ({ order: note.order, text: note.text }));

    if (helpNotes.length > 0 && helpNotes[0].order === helpNotes[helpNotes.length - 1].order && helpNotes.length > 1) {
      warnings.push(`片段 ${frag.id} 的辅助说明 order 相同，先后顺序按原始数组顺序保留`);
    }

    return {
      fragmentId: frag.id,
      pageIndex,
      fields,
      helpNotes,
      droppedPrivateNotes: privateCount
    };
  });

  // 全局唯一性自检：id 与 name 都必须唯一，跨页也不例外。
  const allControlIds = bound.flatMap((b) => b.fields.map((f) => f.id));
  const allControlNames = bound.flatMap((b) => b.fields.map((f) => f.name));
  assertUnique(allControlIds, '控件 id');
  assertUnique(allControlNames, '控件 name');

  const pages = [];
  bound.forEach((b) => {
    let page = pages.find((p) => p.pageIndex === b.pageIndex);
    if (!page) {
      page = { pageIndex: b.pageIndex, fragments: [] };
      pages.push(page);
    }
    page.fragments.push(b);
  });

  return {
    pages,
    totalFragments: bound.length,
    droppedPrivateNotes: dropped.count,
    allControlIds,
    allControlNames,
    warnings
  };
}

function assertUnique(values, label) {
  const seen = new Set();
  for (const v of values) {
    if (seen.has(v)) {
      throw new Error(`合并失败：${label}不唯一 -> ${v}`);
    }
    seen.add(v);
  }
}
