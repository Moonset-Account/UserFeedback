/*
 * fixtures.js — 全部为本地合成数据，不包含任何真实供应商或用户信息。
 * 每个片段都把首个字段命名为 q（id="q"），用于复现 id 冲突；
 * 另含两个辅助说明（有先后）与一条私有校验备注（不得出现在公开预览）。
 */

/**
 * 生成一个惰性表单片段的原始 HTML 字符串（模拟供应商交付物）。
 * @param {number} n 片段序号
 */
export function buildRawFragment(n) {
  const tag = `供应商${n}`;
  return `
  <section class="vendor-fragment" data-vendor="${tag}">
    <h3>${tag} 表单片段</h3>
    <div class="row">
      <label for="q">${tag} · 首个字段（q）</label>
      <input id="q" name="q" type="text" required
             data-private-regex="^[A-Z]{2}-\\d{4}$"
             aria-describedby="q-help-a q-help-b" />
      <p id="q-help-a" class="help-note" data-order="1">${tag}辅助说明一：请按大写字母-数字格式填写</p>
      <p id="q-help-b" class="help-note" data-order="2">${tag}辅助说明二：示例 AB-1234</p>
      <p class="private-note" data-private>私有校验备注 ${n}：正则来源与内部风控规则，禁止公开</p>
    </div>
    <div class="row">
      <label for="amount">${tag} · 金额</label>
      <input id="amount" name="amount" type="number" min="0" step="0.01" />
      <p class="private-note" data-private>私有校验备注 ${n}-B：金额上限为内部合同价，禁止公开</p>
    </div>
  </section>`;
}

/** 生成 n 个原始片段 HTML */
export function buildRawSet(n) {
  return Array.from({ length: n }, (_, i) => ({
    id: `vendor${String(i + 1).padStart(2, '0')}`,
    html: buildRawFragment(i + 1)
  }));
}

/** 32 片段场景（题面规模） */
export const RAW_32 = buildRawSet(32);

/** 45 片段场景（改名冲突扩展规模，分页展示） */
export const RAW_45 = buildRawSet(45);
