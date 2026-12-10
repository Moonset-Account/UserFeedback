/* Right-channel analysis chunk. Separate, larger chunk and never preloaded. */
const CHANNEL = "right";
const CHANNEL_LABEL = "右声道";
const SEED = 20521;
const TARGET_BYTES = 20480;

function hashText(text) {
  let value = 5381;
  for (let index = 0; index < text.length; index += 1) {
    value = (value * 33) ^ text.charCodeAt(index);
  }
  return value >>> 0;
}

function seededValue(cardId, salt) {
  const raw = hashText(`${CHANNEL}:${cardId}:${salt}:${SEED}`);
  return raw / 4294967295;
}

function signedDb(value) {
  return value < 0 ? `−${Math.abs(value).toFixed(2)} dB` : `${value.toFixed(2)} dB`;
}

function getReading(card) {
  return card.querySelector('[data-role="reading"]').textContent.trim();
}

function row(term, value, role) {
  const roleAttribute = role ? ` data-role="${role}"` : "";
  return `<dt>${term}</dt><dd${roleAttribute}>${value}</dd>`;
}

export function mount(card, cardId) {
  const panel = card.querySelector(".card__panel");
  const confidence = 86 + seededValue(cardId, "confidence") * 12;
  const balance = 4 + seededValue(cardId, "balance") * 6;
  const latency = 5.4 + seededValue(cardId, "latency") * 3.8;
  const centroid = 240 + seededValue(cardId, "centroid") * 520;
  panel.innerHTML = `
    <dl class="analysis" data-channel-analysis="${CHANNEL}">
      ${row("声部", CHANNEL_LABEL)}
      ${row("基础文字读数", getReading(card), "analysis-reading")}
      ${row("峰值余量", signedDb(-confidence / 10))}
      ${row("相位平衡", `+${balance.toFixed(2)}%`)}
      ${row("分析延迟", `${latency.toFixed(2)} ms`)}
      ${row("频谱重心", `${centroid.toFixed(1)} Hz`)}
    </dl>`;
}

export const channelInfo = {
  channel: CHANNEL,
  label: CHANNEL_LABEL,
  targetBytes: TARGET_BYTES
};
/* __SYNTHETIC_PADDING__ */
