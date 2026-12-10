/* Left-channel analysis chunk. Loaded only when a left card is first expanded. */
const CHANNEL = "left";
const CHANNEL_LABEL = "左声道";
const SEED = 12289;
const TARGET_BYTES = 12288;

function hashText(text) {
  let value = 2166136261;
  for (let index = 0; index < text.length; index += 1) {
    value ^= text.charCodeAt(index);
    value = Math.imul(value, 16777619);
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
  const confidence = 82 + seededValue(cardId, "confidence") * 14;
  const balance = -7 + seededValue(cardId, "balance") * 5;
  const latency = 3.1 + seededValue(cardId, "latency") * 2.4;
  panel.innerHTML = `
    <dl class="analysis" data-channel-analysis="${CHANNEL}">
      ${row("声部", CHANNEL_LABEL)}
      ${row("基础文字读数", getReading(card), "analysis-reading")}
      ${row("峰值余量", signedDb(-confidence / 10))}
      ${row("相位平衡", `${balance.toFixed(2)}%`)}
      ${row("分析延迟", `${latency.toFixed(2)} ms`)}
    </dl>`;
}

export const channelInfo = {
  channel: CHANNEL,
  label: CHANNEL_LABEL,
  targetBytes: TARGET_BYTES
};
/* __SYNTHETIC_PADDING__ */
