import { LOCALES, ManifestLoader, LocaleSelection } from './core.mjs';

const loader = new ManifestLoader({ delayMs: 0 });
const selection = new LocaleSelection({ loader });

const elements = {
  buttons: [...document.querySelectorAll('[data-locale-option]')],
  status: document.querySelector('[data-role="status"]'),
  error: document.querySelector('[data-role="error"]'),
  title: document.querySelector('[data-role="title"]'),
  locale: document.querySelector('[data-role="locale"]'),
  download: document.querySelector('[data-role="download"]'),
  preview: document.querySelector('[data-role="preview"]'),
  pages: document.querySelector('[data-role="pages"]'),
  stats: document.querySelector('[data-role="stats"]'),
};

const delayInputs = {
  en: document.querySelector('[data-role="delay-en"]'),
  fr: document.querySelector('[data-role="delay-fr"]'),
};
const delayOut = document.querySelector('[data-role="delay-value"]');

function readDelayOverride(locale) {
  const raw = delayInputs[locale]?.value ?? '0';
  const value = Number(raw);
  return Number.isFinite(value) && value > 0 ? Math.min(Math.floor(value), 3000) : 0;
}

function setBusy(isBusy) {
  for (const button of elements.buttons) {
    button.disabled = isBusy;
    button.setAttribute('aria-busy', String(isBusy));
  }
}

function renderStatus(state) {
  if (state.error) {
    elements.status.textContent = `Could not load ${state.requestedLocale}.`;
    elements.error.hidden = false;
    elements.error.textContent = `${state.error.code}: ${state.error.message}`;
  } else if (state.pending) {
    elements.status.textContent = `Loading ${state.requestedLocale}…`;
    elements.error.hidden = true;
    elements.error.textContent = '';
  } else if (state.locale) {
    elements.status.textContent = `Showing ${state.locale}.`;
    elements.error.hidden = true;
    elements.error.textContent = '';
  } else {
    elements.status.textContent = 'Choose a language.';
    elements.error.hidden = true;
    elements.error.textContent = '';
  }

  for (const button of elements.buttons) {
    const active = button.getAttribute('data-locale-option') === state.locale;
    button.setAttribute('aria-pressed', String(active));
  }
}

function renderApplied(state) {
  const applied = Boolean(state.locale) && !state.pending && state.downloadHtml;
  if (!applied) return;

  elements.title.textContent = state.title;
  elements.locale.textContent = state.locale;
  elements.locale.setAttribute('data-locale', state.locale);

  elements.pages.replaceChildren(
    ...state.approvedPages.map((id) => {
      const item = document.createElement('li');
      item.setAttribute('data-page-id', id);
      item.textContent = id;
      return item;
    }),
  );

  // The download link and the in-page preview are derived from the SAME
  // applied state object, so a late stale response can never rewrite them.
  const blob = new Blob([state.downloadHtml], { type: 'text/html' });
  if (elements.download.dataset.objectUrl) {
    URL.revokeObjectURL(elements.download.dataset.objectUrl);
  }
  const objectUrl = URL.createObjectURL(blob);
  elements.download.dataset.objectUrl = objectUrl;
  elements.download.href = objectUrl;
  elements.download.download = state.downloadFilename;
  elements.download.setAttribute('data-locale', state.locale);
  elements.download.textContent = `Download ${state.downloadFilename} (${state.locale})`;
  elements.download.hidden = false;

  elements.preview.replaceChildren();
  const frame = document.createElement('iframe');
  frame.setAttribute('title', `Offline preview (${state.locale})`);
  frame.setAttribute('sandbox', 'allow-scripts');
  frame.srcdoc = state.downloadHtml;
  elements.preview.append(frame);
}

function renderStats(state) {
  const usage = loader.usage();
  const rows = usage.entries.map(
    (entry) => `<li><code>${entry.url}</code> · ${entry.bytes} B transferred</li>`,
  );
  elements.stats.innerHTML = `
    <p data-role="applied-count">applied=${state.appliedCount} · stale-ignored=${state.staleIgnored}</p>
    <p data-role="total-bytes">total transferred=${usage.totalBytes} B (budget 5120 B)</p>
    <ul>${rows.join('')}</ul>
  `;
}

function render(state) {
  renderStatus(state);
  renderApplied(state);
  renderStats(state);
}

selection.subscribe(render);

function applyDelayUi() {
  const en = readDelayOverride('en');
  const fr = readDelayOverride('fr');
  if (delayOut) delayOut.textContent = `en=${en}ms · fr=${fr}ms`;
}

async function select(locale) {
  setBusy(true);
  applyDelayUi();
  const result = await selection.select(locale, { delayMs: readDelayOverride(locale) });
  setBusy(false);
  if (!result.applied && result.reason === 'stale') {
    elements.status.textContent = `Ignored late ${locale} response; showing ${selection.state.locale}.`;
  } else {
    // Re-render status from the authoritative state after the busy flag clears.
    renderStatus(selection.state);
  }
}

for (const button of elements.buttons) {
  button.addEventListener('click', () => {
    const locale = button.getAttribute('data-locale-option');
    if (LOCALES.includes(locale)) select(locale);
  });
}

for (const input of Object.values(delayInputs)) {
  input?.addEventListener('input', applyDelayUi);
}

// Deep-link support: ?locale=fr selects a language on first paint.
const initial = new URLSearchParams(location.search).get('locale');
applyDelayUi();
if (LOCALES.includes(initial)) {
  select(initial);
} else {
  render(selection.state);
}

window.__proofPack = { loader, selection, select };
