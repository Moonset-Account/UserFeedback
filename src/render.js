// 浏览器端展示辅助：把图块与重组内容渲染为只读视图。

import { CHUNK_SIZE, fnv1a } from './data.js';
import { GROUP_SIZE } from './reassembler.js';

function hexPreview(bytes, max = 48) {
  const slice = bytes.slice(0, max);
  const hex = Array.from(slice).map((b) => b.toString(16).padStart(2, '0')).join(' ');
  return bytes.length > max ? `${hex} …` : hex;
}

/** 按 4 块分组渲染图块网格（末组可不足 4 块）。 */
export function renderChunks(container, groups) {
  container.innerHTML = '';
  groups.forEach((group, gi) => {
    const section = document.createElement('section');
    section.className = 'group';
    const title = document.createElement('h3');
    title.textContent = `第 ${gi + 1} 组（${group.length}/${GROUP_SIZE} 块，序号 ${
      group[0].seq
    }–${group[group.length - 1].seq}）`;
    section.appendChild(title);

    const grid = document.createElement('div');
    grid.className = 'chunk-grid';
    for (const { seq, payload } of group) {
      const card = document.createElement('div');
      card.className = 'chunk-card';
      const tag = seq % 2 === 1 ? 'A 口 · 奇' : 'B 口 · 偶';
      card.innerHTML = `
        <div class="chunk-head"><span class="seq">#${seq}</span><span class="port-tag">${tag}</span></div>
        <div class="chunk-meta">${CHUNK_SIZE} 字节</div>
        <code class="chunk-hex">${hexPreview(payload)}</code>`;
      grid.appendChild(card);
    }
    section.appendChild(grid);
    container.appendChild(section);
  });
}

/** 渲染完整拼接内容与校验信息。 */
export function renderAssembled(container, bytes, sourceBatch) {
  const checksum = fnv1a(bytes);
  let byteOk = true;
  const source = new Uint8Array(bytes.length);
  for (const { seq, payload } of sourceBatch) source.set(payload, (seq - 1) * CHUNK_SIZE);
  for (let i = 0; i < bytes.length; i++) {
    if (bytes[i] !== source[i]) { byteOk = false; break; }
  }

  container.innerHTML = `
    <h3>完整内容（按原序号拼接）</h3>
    <dl class="verify-list">
      <div><dt>总字节</dt><dd>${bytes.length}（${(bytes.length / 1024).toFixed(1)} KiB）</dd></div>
      <div><dt>FNV-1a 校验和</dt><dd><code>0x${checksum}</code></dd></div>
      <div><dt>逐字节比对</dt><dd class="${byteOk ? 'ok' : 'bad'}">${byteOk ? '一致 ✓' : '不一致 ✗'}</dd></div>
    </dl>
    <h4>前 256 字节十六进制预览</h4>
    <code class="assembled-hex">${hexPreview(bytes, 256)}</code>
    <div class="download-row">
      <button type="button" id="download-bin">下载重组后的二进制（.bin）</button>
    </div>`;

  container.querySelector('#download-bin').addEventListener('click', () => {
    const blob = new Blob([bytes], { type: 'application/octet-stream' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `reassembled-${bytes.length}.bin`;
    a.click();
    URL.revokeObjectURL(url);
  });
}
