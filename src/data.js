/**
 * 合成样例数据（仅用于本地功能与防御性数据最小化验证）。
 *
 * 题面约束（本文件是这些约束的唯一数据来源）：
 *  - 共 32 个分享组件；
 *  - 编号奇数（01、03、…、31）“已分发”具名标题 title；
 *    编号偶数（02、04、…、32）“省略”具名标题，渲染时必须使用模板内的合法后备标题；
 *  - 每个组件都有通过无名插槽（default）分发的公开正文；
 *  - 每个组件另带一份“未分发的内部草稿” internalDraft：
 *      * marker / ref 是可保留在导出副本中的“草稿标记”（非正文）；
 *      * text / secret / privateSentence 是隐藏草稿正文，
 *        任何屏幕渲染与导出文本都不得包含它们（见 tests/suite.mjs 的隐私断言）。
 *
 * 全部内容均为随题合成的虚构文本，不含任何真实用户数据、凭据或外部地址。
 */

/** 固定的合成口令片段，保证每个组件的草稿密令唯一、可被测试精确检索。 */
const SYNTH_SECRET_SUFFIX = [
  'ALPHA', 'BRAVO', 'CHARLIE', 'DELTA', 'ECHO', 'FOXTROT', 'GOLF', 'HOTEL',
  'INDIA', 'JULIET', 'KILO', 'LIMA', 'MIKE', 'NOVEMBER', 'OSCAR', 'PAPA',
  'QUEBEC', 'ROMEO', 'SIERRA', 'TANGO', 'UNIFORM', 'VICTOR', 'WHISKEY', 'XRAY',
  'YANKEE', 'ZULU', 'ALPHA2', 'BRAVO2', 'CHARLIE2', 'DELTA2', 'ECHO2', 'FOXTROT2',
];

const CATEGORIES = ['活动分享', '产品分享', '通知分享', '内容分享'];

/**
 * 构造 32 个合成组件。
 * @returns {Array<object>}
 */
function buildComponents() {
  const list = [];
  for (let i = 1; i <= 32; i += 1) {
    const nn = String(i).padStart(2, '0');
    const id = `share-${nn}`;
    // 奇数编号提供已分发标题；偶数编号省略标题（distributed.title === null）。
    const titleDistributed = i % 2 === 1;
    const category = CATEGORIES[(i - 1) % CATEGORIES.length];
    const secret = `DRAFT_SECRET_${nn}_${SYNTH_SECRET_SUFFIX[i - 1]}`;
    const marker = `DRAFT-MARKER-${nn}`;
    const privateSentence = `草稿私有句-${nn}-PRIVATE`;

    const bodyBlocks = [
      {
        kind: 'paragraph',
        text: `【${category}·${nn}】这是通过无名插槽分发的公开正文第 1 段，插槽出口按模板声明顺序渲染。`,
      },
      {
        kind: 'paragraph',
        text: `公开正文第 2 段（组件 ${nn}）：无论父级以何种顺序传入插槽内容，呈现顺序都以组件模板的插槽出口顺序为准。`,
      },
    ];

    // 每 8 个组件在已分发正文中放入一段合成的特殊字符样本，
    // 用于验证输出转义（这些是已分发的公开内容，不是内部草稿）。
    if (i % 8 === 3) {
      bodyBlocks.push({
        kind: 'paragraph',
        text: `转义样本 ${nn}：特殊字符 <b>&"'"</b> 与 <img src="synthetic-${nn}.png" alt="样本"> 应被原样转义为文本。`,
      });
    }

    list.push({
      id,
      ordinal: i,
      category,
      /** 模板自带的合法后备文案（公开副本的一部分，不是草稿）。 */
      fallback: {
        title: `分享组件 ${nn} · 合法后备标题（${category}）`,
        defaultBlocks: [
          {
            kind: 'paragraph',
            text: `这是分享组件 ${nn} 无名插槽的合法后备正文：当未分发正文时，由组件模板提供该段公开文案。`,
          },
        ],
      },
      /** 实际分发给插槽的内容；title 为 null 表示该具名插槽未分发。 */
      distributed: {
        title: titleDistributed
          ? `已分发标题 · ${category} ${nn}：插槽内容取代后备文案`
          : null,
        body: bodyBlocks,
      },
      /**
       * 未分发的内部草稿。渲染层与公开导出层只允许使用 marker/ref 作为追踪标记，
       * 绝不允许把 text/secret/privateSentence 写入任何输出文本。
       */
      internalDraft: {
        marker,
        ref: `internal-drafts/${id}`,
        text: `【合成内部草稿·禁止公开】组件 ${nn} 的未分发草稿正文，内含合成密令 ${secret}；待删句子：${privateSentence}。`,
        secret,
        privateSentence,
      },
    });
  }
  return list;
}

export const COMPONENTS = Object.freeze(buildComponents());

/** 题面要求的固定规模。 */
export const COMPONENT_COUNT = 32;
