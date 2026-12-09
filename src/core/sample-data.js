/**
 * sample-data.js — 随题合成的多语言页面样例（唯一输入数据，全部为虚构内容）。
 *
 * 设计：
 * - 恰好 32 个 <p data-pid="P01..P32">，基础语境按 中文(zh-Hans) → English(en)
 *   → العربية(ar) 严格循环交错（P31=zh，P32=en）。
 * - P01 直接位于 <main lang="zh-Hans"> 下，继承最外层祖先语言；
 *   其余段落各自位于 <section lang/dir> 语境容器中（外层祖先）；
 *   P04 额外包一层 lang="" dir="" 的 bridge，验证空属性穿透继承。
 * - 多个段落含行内 <span lang=... dir=...>，把个别词切回另一种语言/方向。
 * - 混有必须清除的私人编辑者标记：editor-note 自定义标签、editor-mark 类元素、
 *   data-editor-* 属性（含直接挂在保留段落 <p> 上的情况）、HTML 注释、
 *   以及正文文本节点里的【编辑者编号：NN】。
 * - READINGS 是随题合成的“读音”对照表（汉字拼音 / 阿拉伯语转写 / 英语注音），
 *   仅供本地逐词核验，不访问任何外部词典或服务。
 */

export const CONTEXTS = {
  zh: { lang: 'zh-Hans', dir: 'ltr', label: '中文（简体）', short: '中' },
  en: { lang: 'en', dir: 'ltr', label: 'English', short: 'EN' },
  ar: { lang: 'ar', dir: 'rtl', label: 'العربية', short: 'ع' },
};

export const PARAGRAPH_SPECS = [
  {
    pid: 'P01', ctx: 'zh',
    html: '多语言页面导出局部节选时，语言标记必须随内容一起保留。',
  },
  {
    pid: 'P02', ctx: 'en',
    html: 'An exported excerpt must keep the same effective language and direction<!-- editor-id: ED-02 --> as the original <span lang="zh-Hans" dir="ltr">原位置</span>.',
  },
  {
    pid: 'P03', ctx: 'ar',
    html: 'عند تصدير مقطع من صفحة متعددة اللغات، يجب أن تبقى لغة القراءة واتجاه الكتابة كما في الموضع الأصلي، مع سمتَي <span lang="en" dir="ltr">lang</span> و<span lang="en" dir="ltr">dir</span>.',
  },
  {
    pid: 'P04', ctx: 'zh', bridge: true,
    html: '段落会继承外层祖先的语言；空的语言属性会被忽略，例如阿拉伯语词 <span lang="ar" dir="rtl">وراثة</span> 仍按右向左书写。',
  },
  {
    pid: 'P05', ctx: 'en',
    html: 'Individual inline words may switch back to their original language without changing the paragraph context, such as <span lang="ar" dir="rtl">كلمة</span>.<editor-note data-editor-id="ED-05" data-editor-name="合成编辑（P05）"><span class="editor-note-text">私人编辑标签 ED-05，不得导出</span></editor-note>',
  },
  {
    pid: 'P06', ctx: 'ar',
    html: 'تتداخل ثلاثون فقرة في سياقات صينية وإنجليزية وعربية، ويُراجع كل كلمة على حدة؛ مثال على التبديل <span lang="zh-Hans" dir="ltr">逐词核对</span>.<span class="editor-mark" data-editor-number="6" data-editor-id="ED-06" aria-hidden="true">编辑标记 6</span>',
  },
  {
    pid: 'P07', ctx: 'zh', pAttrs: 'data-editor-id="ED-07" class="paragraph-editor-attr"',
    html: '导出的片段只保留语言与方向信息，不保留私人编辑者编号 <span lang="en" dir="ltr">ID</span>。',
  },
  {
    pid: 'P08', ctx: 'en',
    html: 'The exporter must remove editor tags, editor attributes and editor comments before serialization, including the Arabic word <span lang="ar" dir="rtl">محرر</span>.<editor-note data-editor-id="ED-08"><span>ED-08 editor only</span></editor-note>',
  },
  {
    pid: 'P09', ctx: 'ar',
    html: 'ظهرت كلمات عربية من اليسار إلى اليمين بعد فقدان سياق سمة <span lang="en" dir="ltr">lang</span>؛ هذا هو العيب الذي يجب منعه.<span class="editor-mark" data-editor-number="9" data-editor-id="ED-09">⑨</span>',
  },
  {
    pid: 'P10', ctx: 'zh',
    html: '导出后会扫描序列化结果，确保不残留编辑者编号；语言与方向则逐词核对，目标是 <span lang="en" dir="ltr">residue-free</span>。【编辑者编号：10】',
  },
  {
    pid: 'P11', ctx: 'en',
    html: 'Thirty-two paragraphs alternate across Chinese, English and Arabic contexts, and every word is checked.<span lang="zh-Hans" dir="ltr">三十两段交错</span><!-- editor-id: ED-11 -->',
  },
  {
    pid: 'P12', ctx: 'ar',
    html: 'يُطبَّق حلّان: تثبيت اللغة والاتجاه على الفقرة المصدرة، وتنقية كل وسوم المحرر؛ كلمة <span lang="en" dir="ltr">export</span> مثال على التبديل.<span class="editor-mark" data-editor-number="12" data-editor-id="ED-12">12</span>',
  },
  {
    pid: 'P13', ctx: 'zh',
    html: '行内词可以携带自己的语言标记；清除编辑属性时不会误删语言属性，例如 <span lang="ar" dir="rtl" data-editor-id="ED-13">مرحبا</span> 仍保留阿拉伯语身份。',
  },
  {
    pid: 'P14', ctx: 'en',
    html: 'Even inside an English inline word such as <span lang="en" dir="ltr">Runtime<editor-note data-editor-id="ED-14"><span>ED-14 private note</span></editor-note></span>, the accompanying private editor tag must not be copied.',
  },
  {
    pid: 'P15', ctx: 'ar',
    html: 'حالة حدودية: سمة اللغة الفارغة على الغلاف الوسيط تتساقط إلى السياق الخارجي، وكلمة <span lang="en" dir="ltr">boundary</span> تبقى لاتينية.<editor-note data-editor-id="ED-15" data-editor-number="15"><span>ED-15</span></editor-note>',
  },
  {
    pid: 'P16', ctx: 'zh',
    html: '核验报告同时给出源位置与导出结果的有效语言、书写方向和读音，便于 <span lang="en" dir="ltr">audit</span> 复核。',
  },
  {
    pid: 'P17', ctx: 'en',
    html: 'Readings are resolved from the same effective language chain, so pinyin and transliteration stay aligned with <span lang="zh-Hans" dir="ltr">读音</span>.<span class="editor-mark" data-editor-id="ED-17">EDITOR-17</span>',
  },
  {
    pid: 'P18', ctx: 'ar',
    html: 'تُحفظ القراءة الصحيحة لكل كلمة حتى عند تبديل اللغة داخل الفقرة، بما في ذلك كلمة <span lang="en" dir="ltr">pinyin</span>.',
  },
  {
    pid: 'P19', ctx: 'zh',
    html: '选择部分段落导出时，每段仍自带明确的语言与方向，不依赖外层容器，例如 <span lang="ar" dir="rtl">تصدير جزئي</span>。',
  },
  {
    pid: 'P20', ctx: 'en',
    html: 'Partial export can include non-contiguous paragraphs from different contexts in one fragment, such as the Arabic excerpt <span lang="ar" dir="rtl">مقتطف</span>.<!-- editor-id: ED-20 -->',
  },
  {
    pid: 'P21', ctx: 'ar',
    html: 'لا يجوز نسخ وسوم المحرر الخاصة عند إعادة بناء سياق اللغة؛ مبدأ <span lang="en" dir="ltr">data minimization</span> يقتضي حذفها.<editor-note data-editor-id="ED-21"><span>ED-21 private</span></editor-note>',
  },
  {
    pid: 'P22', ctx: 'zh',
    html: '数据最小化要求只携带核验所需的内容，不复制私人标签与编号，即 <span lang="en" dir="ltr">data minimization</span>。',
  },
  {
    pid: 'P23', ctx: 'en',
    html: 'Performance is checked on all thirty-two paragraphs with hundreds of word tokens in one pass, including the Chinese word <span lang="zh-Hans" dir="ltr">性能</span>.<span class="editor-mark" data-editor-number="23" data-editor-id="ED-23">23</span>',
  },
  {
    pid: 'P24', ctx: 'ar',
    html: 'تُقاس سرعة التحقق على اثنتين وثلاثين فقرة، وتُعرض النتائج لكل كلمة، بما في ذلك كلمة <span lang="en" dir="ltr">performance</span>.',
  },
  {
    pid: 'P25', ctx: 'zh',
    html: '本地静态服务即可打开入口，不需要联网安装任何依赖，地址只使用 <span lang="en" dir="ltr">localhost</span>。',
  },
  {
    pid: 'P26', ctx: 'en',
    html: 'All fixtures are synthetic; no external site, credential or upload is involved, and the Arabic phrase <span lang="ar" dir="rtl">بيانات اصطناعية</span> is invented for this task.<!-- editor-id: ED-26; do not export -->',
  },
  {
    pid: 'P27', ctx: 'ar',
    html: 'كل المدخلات تركيبية ومحلية، ولا يوجد أي اتصال بخارج الشبكة، بما في ذلك العبارة الصينية <span lang="zh-Hans" dir="ltr">合成输入</span>.',
  },
  {
    pid: 'P28', ctx: 'zh',
    html: '测试覆盖正常导出、跨语境交错、空属性、嵌套编辑标签与残留扫描，以及 <span lang="en" dir="ltr">boundary</span> 边界情形。',
  },
  {
    pid: 'P29', ctx: 'en',
    html: 'The browser test page runs the real DOM pipeline and reports every assertion with pass or fail, including the Arabic word <span lang="ar" dir="rtl">اختبار</span>.<editor-note data-editor-id="ED-29"><span>ED-29</span></editor-note>',
  },
  {
    pid: 'P30', ctx: 'ar',
    html: 'عند فتح صفحة الاختبار تظهر نتائج الفحوص الحقيقية، ويمكن تشغيل اختبارات <span lang="en" dir="ltr">Node</span> أيضًا.<span class="editor-mark" data-editor-number="30" data-editor-id="ED-30">30</span>',
  },
  {
    pid: 'P31', ctx: 'zh', pAttrs: 'data-editor-id="ED-31" class="paragraph-editor-attr"',
    html: '最终导出的阿拉伯语段落保持右向左（<span lang="ar" dir="rtl">يمين إلى يسار</span>），行内英文词保持左向右 <span lang="en" dir="ltr">RTL</span>，编号零残留。',
  },
  {
    pid: 'P32', ctx: 'en',
    html: 'Thirty-two paragraphs, three language contexts, one verified excerpt: language and direction match the source position <span lang="zh-Hans" dir="ltr">与原位置一致</span>.<!-- editor-id: ED-32 -->',
  },
];

/**
 * 生成完整合成页面 HTML（“原页”）。
 * P01 直接挂在 main 下继承 main 的 zh-Hans；其余每段一个语境 section；
 * P04 的 bridge 使用空 lang/dir 验证穿透。
 */
export function buildSampleHtml(specs = PARAGRAPH_SPECS) {
  const items = specs.map((s) => {
    const c = CONTEXTS[s.ctx];
    const pTag = `<p data-pid="${s.pid}" data-ctx="${s.ctx}"${s.pAttrs ? ` ${s.pAttrs}` : ''}>${s.html}</p>`;
    const body = s.bridge
      ? `<div class="bridge bridge-empty" lang="" dir="">${pTag}</div>`
      : pTag;
    if (s.pid === 'P01') {
      return `        ${body}`;
    }
    return `        <section class="ctx ctx-${s.ctx}" lang="${c.lang}" dir="${c.dir}" data-context="${s.ctx}">
          ${body}
        </section>`;
  }).join('\n');

  return `<!-- 合成样例页面：仅用于本地功能与核验；所有人物、编号、文本均为虚构 -->
<div id="sample-page" class="sample-page" lang="zh-Hans" dir="ltr" data-synthetic="feedback-uid-49563">
  <header class="sample-header">
    <p class="sample-kicker">SYNTHETIC FIXTURE · 合成多语言页面 · 仅 localhost</p>
    <h1>多语言节选导出：语言、方向与读音一致性核验样例</h1>
    <p class="sample-desc">32 个段落按 中文 / English / العربية 交错排列。段落语言继承外层祖先，个别行内词用 <code>lang</code> 切回原语言；私人编辑标签与编号用于验证“导出即清除”。</p>
    <editor-note data-editor-id="ED-000" data-editor-name="合成编辑（页头）">
      <span class="editor-note-text">私人编辑标签 ED-000：导出节选时不得跟随祖先复制</span>
    </editor-note>
  </header>
  <main id="sample-main" class="sample-main" lang="zh-Hans" dir="ltr">
${items}
  </main>
  <footer class="sample-footer">
    <p>本页全部文本为随题合成样例，只在本机 localhost 静态服务中使用；不连接外部站点、不读取凭据、不上传任何数据。</p>
    <editor-note data-editor-id="ED-999" data-editor-name="合成编辑（页脚）"><span>footer editor note ED-999</span></editor-note>
  </footer>
</div>`;
}

export const SAMPLE_HTML = buildSampleHtml();

/**
 * 随题合成读音表（本地对照，不联网）。
 * 键：`完整语言标签|小写词面`。中文按字给拼音，阿拉伯语给 ASCII 转写，英语给 IPA。
 */
export const READINGS = {
  // —— 中文（简体）按字 ——
  'zh-Hans|多': 'duō', 'zh-Hans|语': 'yǔ', 'zh-Hans|言': 'yán', 'zh-Hans|页': 'yè',
  'zh-Hans|面': 'miàn', 'zh-Hans|导': 'dǎo', 'zh-Hans|出': 'chū', 'zh-Hans|局': 'jú',
  'zh-Hans|部': 'bù', 'zh-Hans|节': 'jié', 'zh-Hans|选': 'xuǎn', 'zh-Hans|时': 'shí',
  'zh-Hans|标': 'biāo', 'zh-Hans|记': 'jì', 'zh-Hans|必': 'bì', 'zh-Hans|须': 'xū',
  'zh-Hans|随': 'suí', 'zh-Hans|内': 'nèi', 'zh-Hans|容': 'róng', 'zh-Hans|一': 'yī',
  'zh-Hans|起': 'qǐ', 'zh-Hans|保': 'bǎo', 'zh-Hans|留': 'liú', 'zh-Hans|段': 'duàn',
  'zh-Hans|落': 'luò', 'zh-Hans|会': 'huì', 'zh-Hans|继': 'jì', 'zh-Hans|承': 'chéng',
  'zh-Hans|外': 'wài', 'zh-Hans|层': 'céng', 'zh-Hans|祖': 'zǔ', 'zh-Hans|先': 'xiān',
  'zh-Hans|的': 'de', 'zh-Hans|空': 'kōng', 'zh-Hans|属': 'shǔ', 'zh-Hans|性': 'xìng',
  'zh-Hans|被': 'bèi', 'zh-Hans|忽': 'hū', 'zh-Hans|略': 'lüè', 'zh-Hans|例': 'lì',
  'zh-Hans|如': 'rú', 'zh-Hans|阿': 'ā', 'zh-Hans|拉': 'lā', 'zh-Hans|伯': 'bó',
  'zh-Hans|词': 'cí', 'zh-Hans|仍': 'réng', 'zh-Hans|按': 'àn', 'zh-Hans|右': 'yòu',
  'zh-Hans|向': 'xiàng', 'zh-Hans|左': 'zuǒ', 'zh-Hans|书': 'shū', 'zh-Hans|写': 'xiě',
  'zh-Hans|只': 'zhǐ', 'zh-Hans|片': 'piàn', 'zh-Hans|私': 'sī', 'zh-Hans|人': 'rén',
  'zh-Hans|编': 'biān', 'zh-Hans|辑': 'jí', 'zh-Hans|者': 'zhě', 'zh-Hans|号': 'hào',
  'zh-Hans|后': 'hòu', 'zh-Hans|扫': 'sǎo', 'zh-Hans|描': 'miáo', 'zh-Hans|序': 'xù',
  'zh-Hans|列': 'liè', 'zh-Hans|化': 'huà', 'zh-Hans|结': 'jié', 'zh-Hans|果': 'guǒ',
  'zh-Hans|确': 'què', 'zh-Hans|保': 'bǎo', 'zh-Hans|残': 'cán', 'zh-Hans|则': 'zé',
  'zh-Hans|逐': 'zhú', 'zh-Hans|核': 'hé', 'zh-Hans|对': 'duì', 'zh-Hans|行': 'háng',
  'zh-Hans|可': 'kě', 'zh-Hans|以': 'yǐ', 'zh-Hans|携': 'xié', 'zh-Hans|带': 'dài',
  'zh-Hans|自': 'zì', 'zh-Hans|己': 'jǐ', 'zh-Hans|清': 'qīng', 'zh-Hans|除': 'chú',
  'zh-Hans|不': 'bù', 'zh-Hans|误': 'wù', 'zh-Hans|删': 'shān', 'zh-Hans|报': 'bào',
  'zh-Hans|告': 'gào', 'zh-Hans|同': 'tóng', 'zh-Hans|给': 'gěi', 'zh-Hans|源': 'yuán',
  'zh-Hans|位': 'wèi', 'zh-Hans|置': 'zhì', 'zh-Hans|与': 'yǔ', 'zh-Hans|有': 'yǒu',
  'zh-Hans|效': 'xiào', 'zh-Hans|方': 'fāng', 'zh-Hans|和': 'hé', 'zh-Hans|读': 'dú',
  'zh-Hans|音': 'yīn', 'zh-Hans|择': 'zé', 'zh-Hans|每': 'měi', 'zh-Hans|明': 'míng',
  'zh-Hans|依': 'yī', 'zh-Hans|赖': 'lài', 'zh-Hans|器': 'qì', 'zh-Hans|数': 'shù',
  'zh-Hans|据': 'jù', 'zh-Hans|最': 'zuì', 'zh-Hans|小': 'xiǎo', 'zh-Hans|要': 'yāo',
  'zh-Hans|求': 'qiú', 'zh-Hans|所': 'suǒ', 'zh-Hans|需': 'xū', 'zh-Hans|复': 'fù',
  'zh-Hans|制': 'zhì', 'zh-Hans|签': 'qiān', 'zh-Hans|本': 'běn', 'zh-Hans|地': 'dì',
  'zh-Hans|静': 'jìng', 'zh-Hans|态': 'tài', 'zh-Hans|服': 'fú', 'zh-Hans|务': 'wù',
  'zh-Hans|即': 'jí', 'zh-Hans|打': 'dǎ', 'zh-Hans|开': 'kāi', 'zh-Hans|入': 'rù',
  'zh-Hans|口': 'kǒu', 'zh-Hans|需': 'xū', 'zh-Hans|要': 'yào', 'zh-Hans|联': 'lián',
  'zh-Hans|网': 'wǎng', 'zh-Hans|安': 'ān', 'zh-Hans|装': 'zhuāng', 'zh-Hans|任': 'rèn',
  'zh-Hans|何': 'hé', 'zh-Hans|测': 'cè', 'zh-Hans|试': 'shì', 'zh-Hans|覆': 'fù',
  'zh-Hans|盖': 'gài', 'zh-Hans|正': 'zhèng', 'zh-Hans|常': 'cháng', 'zh-Hans|跨': 'kuà',
  'zh-Hans|境': 'jìng', 'zh-Hans|交': 'jiāo', 'zh-Hans|错': 'cuò', 'zh-Hans|嵌': 'qiàn',
  'zh-Hans|套': 'tào', 'zh-Hans|终': 'zhōng', 'zh-Hans|英': 'yīng', 'zh-Hans|零': 'líng',
  'zh-Hans|三': 'sān', 'zh-Hans|十': 'shí', 'zh-Hans|两': 'liǎng', 'zh-Hans|性': 'xìng',
  'zh-Hans|能': 'néng', 'zh-Hans|合': 'hé', 'zh-Hans|成': 'chéng', 'zh-Hans|输': 'shū',
  'zh-Hans|致': 'zhì',
  // 补充：32 段正文实际出现的其余汉字（覆盖率测试逐字核对）
  'zh-Hans|信': 'xìn', 'zh-Hans|息': 'xī', 'zh-Hans|目': 'mù', 'zh-Hans|是': 'shì',
  'zh-Hans|身': 'shēn', 'zh-Hans|份': 'fèn', 'zh-Hans|便': 'biàn', 'zh-Hans|于': 'yú',
  'zh-Hans|分': 'fēn', 'zh-Hans|以': 'yǐ', 'zh-Hans|及': 'jí', 'zh-Hans|边': 'biān',
  'zh-Hans|界': 'jiè', 'zh-Hans|情': 'qíng', 'zh-Hans|形': 'xíng', 'zh-Hans|持': 'chí',
  'zh-Hans|文': 'wén', 'zh-Hans|原': 'yuán', 'zh-Hans|验': 'yàn', 'zh-Hans|址': 'zhǐ',
  'zh-Hans|使': 'shǐ', 'zh-Hans|用': 'yòng',

  // —— 阿拉伯语（ASCII 转写） ——
  'ar|عند': 'inda', 'ar|تصدير': 'tasdir', 'ar|مقطع': 'maqta', 'ar|من': 'min',
  'ar|صفحة': 'safha', 'ar|متعددة': 'mutaaddida', 'ar|اللغات': 'al-lughat',
  'ar|يجب': 'yajib', 'ar|أن': 'an', 'ar|تبقى': 'tabqa', 'ar|لغة': 'lugha',
  'ar|القراءة': 'al-qiraa', 'ar|واتجاه': 'wa-ittijah', 'ar|الكتابة': 'al-kitaba',
  'ar|كما': 'kama', 'ar|في': 'fi', 'ar|الموضع': 'al-mawdi', 'ar|الأصلي': 'al-asli',
  'ar|سمتي': 'simatay',
  'ar|وراثة': 'wiratha', 'ar|كلمة': 'kalima', 'ar|تتداخل': 'tatadakhul',
  'ar|ثلاثون': 'thalathun', 'ar|فقرة': 'faqra', 'ar|سياقات': 'siyagat',
  'ar|صينية': 'siniyya', 'ar|وإنجليزية': 'wa-ingliziyya', 'ar|وعربية': 'wa-arabiyya',
  'ar|ويُراجع': 'wa-yuraja', 'ar|كل': 'kull', 'ar|على': 'ala', 'ar|حدة': 'hadda',
  'ar|محرر': 'muharrir', 'ar|ظهرت': 'zaharat', 'ar|كلمات': 'kalimat',
  'ar|عربية': 'arabiyya', 'ar|اليسار': 'al-yasar', 'ar|إلى': 'ila',
  'ar|اليمين': 'al-yamin', 'ar|بعد': 'baad', 'ar|فقدان': 'fuqdan',
  'ar|سياق': 'siyag', 'ar|السمة': 'al-sima', 'ar|يطبق': 'yutabbaq',
  'ar|حلان': 'hallan', 'ar|تثبيت': 'tathbit', 'ar|اللغة': 'al-lugha',
  'ar|والاتجاه': 'wa-l-ittijah', 'ar|الفقرة': 'al-faqra', 'ar|المصدرة': 'al-musaddara',
  'ar|وتنقية': 'wa-tanqiya', 'ar|وسوم': 'wusum', 'ar|المحرر': 'al-muharrir',
  'ar|حتى': 'hatta', 'ar|داخل': 'dakhil', 'ar|إنجليزية': 'ingliziyya',
  'ar|مثل': 'mithl', 'ar|لا': 'la', 'ar|ينسخ': 'yansakh', 'ar|وسم': 'wasm',
  'ar|المرافق': 'al-murafiq', 'ar|حالة': 'hala', 'ar|حدودية': 'hududiyya',
  'ar|الفارغة': 'al-farigha', 'ar|الغلاف': 'al-ghilaf', 'ar|الوسيط': 'al-wasit',
  'ar|تتساقط': 'tatasaqat', 'ar|الخارجي': 'al-khariji', 'ar|تحفظ': 'tuhfaz',
  'ar|الصحيحة': 'al-sahiha', 'ar|لكل': 'li-kull', 'ar|تبديل': 'tabdil',
  'ar|جزئي': 'juzii', 'ar|مقتطف': 'muqataf', 'ar|يجوز': 'yajuz',
  'ar|نسخ': 'naskh', 'ar|الخاصة': 'al-khassa', 'ar|إعادة': 'iada',
  'ar|بناء': 'bina', 'ar|تقاس': 'tuqas', 'ar|سرعة': 'sura',
  'ar|التحقق': 'al-tahaqquq', 'ar|اثنتين': 'ithnatayn', 'ar|وثلاثين': 'wa-thalathin',
  'ar|وتعرض': 'wa-turaad', 'ar|النتائج': 'al-nataij', 'ar|بيانات': 'bayanat',
  'ar|اصطناعية': "istina'iyya", 'ar|المدخلات': 'al-mudkhalat',
  'ar|تركيبية': 'tarkibiyya', 'ar|ومحلية': 'wa-mahalliyya', 'ar|ولا': 'wa-la',
  'ar|يوجد': 'yujad', 'ar|أي': 'ayy', 'ar|اتصال': 'ittisal',
  'ar|بخارج': 'bi-kharij', 'ar|الشبكة': 'al-shabaka', 'ar|اختبار': 'ikhtibar',
  'ar|فتح': 'fath', 'ar|الاختبار': 'al-ikhtibar', 'ar|تظهر': 'tazhar',
  'ar|الفحوص': 'al-fuhus', 'ar|الحقيقية': 'al-haqiqiyya', 'ar|ويمكن': 'wa-yumkin',
  'ar|تشغيل': 'tashghil', 'ar|اختبارات': 'ikhtibarat', 'ar|ايضا': 'aydan',
  'ar|يمين': 'yamin', 'ar|يسار': 'yasar',
  // 补充：各段实际出现的词（含连接冠词与定冠词形式；查表时会做音符归一）
  'ar|و': 'wa', 'ar|مع': "ma'a", 'ar|مثال': 'mithal', 'ar|التبديل': 'al-tabdil',
  'ar|هذا': 'hadha', 'ar|هو': 'huwa', 'ar|العيب': 'al-aib', 'ar|الذي': 'alladhi',
  'ar|منعه': "man'ahu", 'ar|مرحبا': 'marhaba', 'ar|سمة': 'sima',
  'ar|السياق': 'al-siyag', 'ar|وكلمة': 'wa-kalima', 'ar|لاتينية': 'latiniyya',
  'ar|بما': 'bima', 'ar|ذلك': 'dhalika', 'ar|مبدأ': 'mabda',
  'ar|يقتضي': 'yaqtadi', 'ar|حذفها': 'hadhfiha', 'ar|العبارة': 'al-ibara',
  'ar|الصينية': 'al-siniyya',

  // —— 英语（IPA 注音，键为小写词形） ——
  'en|an': '/æn/', 'en|exported': '/ɪkˈspɔːrtɪd/', 'en|excerpt': '/ˈeksɜːrpt/',
  'en|must': '/mʌst/', 'en|keep': '/kiːp/', 'en|the': '/ðə/', 'en|same': '/seɪm/',
  'en|effective': '/ɪˈfektɪv/', 'en|language': '/ˈlæŋɡwɪdʒ/', 'en|and': '/ænd/',
  'en|direction': '/dəˈrekʃn/', 'en|as': '/æz/', 'en|original': '/əˈrɪdʒənl/',
  'en|individual': '/ˌɪndɪˈvɪdʒuəl/', 'en|inline': '/ˌɪnˈlaɪn/', 'en|words': '/wɜːrdz/',
  'en|may': '/meɪ/', 'en|switch': '/swɪtʃ/', 'en|back': '/bæk/', 'en|to': '/tuː/',
  'en|their': '/ðer/', 'en|without': '/wɪðˈaʊt/', 'en|changing': '/ˈtʃeɪndʒɪŋ/',
  'en|paragraph': '/ˈpærəɡræf/', 'en|context': '/ˈkɒntekst/',
  'en|exporter': '/ɪkˈspɔːtər/', 'en|remove': '/rɪˈmuːv/', 'en|editor': '/ˈedɪtər/',
  'en|tags': '/tæɡz/', 'en|attributes': '/əˈtrɪbjuːts/', 'en|comments': '/ˈkɒments/',
  'en|before': '/bɪˈfɔːr/', 'en|serialization': '/ˌsɪəriəlaɪˈzeɪʃn/',
  'en|thirty': '/ˈθɜːrti/', 'en|two': '/tuː/', 'en|alternate': '/ˈɔːltərneɪt/',
  'en|across': '/əˈkrɒs/', 'en|chinese': '/ˌtʃaɪˈniːz/', 'en|english': '/ˈɪŋɡlɪʃ/',
  'en|arabic': '/ˈærəbɪk/', 'en|contexts': '/ˈkɒnteksts/', 'en|every': '/ˈevri/',
  'en|word': '/wɜːrd/', 'en|is': '/ɪz/', 'en|checked': '/tʃekt/',
  'en|boundary': '/ˈbaʊndri/', 'en|case': '/keɪs/', 'en|empty': '/ˈempti/',
  'en|attribute': '/əˈtrɪbjuːt/', 'en|on': '/ɒn/', 'en|a': '/ə/',
  'en|bridge': '/brɪdʒ/', 'en|wrapper': '/ˈræpər/', 'en|fall': '/fɔːl/',
  'en|through': '/θruː/', 'en|outer': '/ˈaʊtər/', 'en|readings': '/ˈriːdɪŋz/',
  'en|are': '/ɑːr/', 'en|resolved': '/rɪˈzɒlvd/', 'en|from': '/frʌm/',
  'en|chain': '/tʃeɪn/', 'en|so': '/soʊ/', 'en|pinyin': '/ˈpɪnˈjɪn/',
  'en|transliteration': '/ˌtrænzlɪtəˈreɪʃn/', 'en|stay': '/steɪ/',
  'en|aligned': '/əˈlaɪnd/', 'en|partial': '/ˈpɑːrʃl/', 'en|can': '/kæn/',
  'en|include': '/ɪnˈkluːd/', 'en|non': '/nɒn/', 'en|contiguous': '/kənˈtɪɡjuəs/',
  'en|paragraphs': '/ˈpærəɡræfs/', 'en|different': '/ˈdɪfrənt/', 'en|in': '/ɪn/',
  'en|one': '/wʌn/', 'en|fragment': '/ˈfræɡmənt/', 'en|performance': '/pərˈfɔːrməns/',
  'en|all': '/ɔːl/', 'en|hundreds': '/ˈhʌndrədz/', 'en|of': '/ʌv/',
  'en|tokens': '/ˈtoʊkənz/', 'en|pass': '/pæs/', 'en|fixtures': '/ˈfɪkstʃərz/',
  'en|synthetic': '/sɪnˈθetɪk/', 'en|no': '/noʊ/', 'en|external': '/ɪkˈstɜːrnl/',
  'en|site': '/saɪt/', 'en|credential': '/krəˈdenʃl/', 'en|or': '/ɔːr/',
  'en|upload': '/ˈʌploʊd/', 'en|involved': '/ɪnˈvɒlvd/', 'en|browser': '/ˈbraʊzər/',
  'en|test': '/test/', 'en|page': '/peɪdʒ/', 'en|runs': '/rʌnz/', 'en|real': '/riːl/',
  'en|dom': '/diː-oʊ-ɛm/', 'en|pipeline': '/ˈpaɪplaɪn/', 'en|reports': '/rɪˈpɔːrts/',
  'en|assertion': '/əˈsɜːrʃn/', 'en|with': '/wɪð/', 'en|fail': '/feɪl/',
  'en|three': '/θriː/', 'en|verified': '/ˈverɪfaɪd/', 'en|match': '/mætʃ/',
  'en|source': '/sɔːrs/', 'en|position': '/pəˈzɪʃn/', 'en|id': '/ˌaɪˈdiː/',
  'en|residue': '/ˈrezɪduː/', 'en|free': '/friː/', 'en|audit': '/ˈɔːdɪt/',
  'en|data': '/ˈdeɪtə/', 'en|minimization': '/ˌmɪnɪmaɪˈzeɪʃn/',
  'en|localhost': '/ˈloʊkəst-hɒst/', 'en|rtl': '/ˌɑːr-tiː-ˈel/',
  'en|lang': '/læŋ/', 'en|dir': '/diː-aɪ-ɑːr/', 'en|runtime': '/ˈrʌntaɪm/',
  'en|node': '/noʊd/', 'en|export': '/ɪkˈspɔːrt/',
  // 补充：各段正文实际出现的其余英语词
  'en|such': '/sʌtʃ/', 'en|including': '/ɪnˈkluːdɪŋ/', 'en|even': '/ˈiːvn/',
  'en|inside': '/ˌɪnˈsaɪd/', 'en|accompanying': '/əˈkʌmpəniɪŋ/', 'en|private': '/ˈpraɪvət/',
  'en|tag': '/tæɡ/', 'en|not': '/nɒt/', 'en|be': '/biː/', 'en|copied': '/ˈkɒpid/',
  'en|phrase': '/freɪz/', 'en|invented': '/ɪnˈventɪd/', 'en|for': '/fɔːr/',
  'en|this': '/ðɪs/', 'en|task': '/tɑːsk/',
};

export const SAMPLE_META = {
  title: '多语言节选导出与逐词核验台',
  paragraphCount: PARAGRAPH_SPECS.length,
  contexts: ['zh', 'en', 'ar'],
  note: '全部为随题合成输入；仅通过 localhost 静态服务在本地运行。',
};
