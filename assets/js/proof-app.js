/* Synthetic proof-legend renderer and lazy theme loader.
 * No external requests except the local legend JSON and the selected theme CSS.
 */
(function proofApp() {
  'use strict';

  const root = document.documentElement;
  const body = document.body;
  const mode = body.dataset.mode === 'internal' ? 'internal' : 'public';

  const THEME_HREFS = {
    public: {
      light: 'assets/css/themes/light.css',
      dark: 'assets/css/themes/dark.css'
    },
    internal: {
      light: 'proof/internal/themes/light.internal.css',
      dark: 'proof/internal/themes/dark.internal.css'
    }
  }[mode];

  const STORAGE_KEY = 'proof-legend-theme';
  const state = {
    mode,
    initialTheme: root.dataset.theme === 'dark' ? 'dark' : 'light',
    theme: null,
    ready: false,
    error: null
  };

  window.__proofState = state;

  function readStoredTheme() {
    try {
      const value = window.localStorage.getItem(STORAGE_KEY);
      return value === 'light' || value === 'dark' ? value : null;
    } catch {
      return null;
    }
  }

  function writeStoredTheme(theme) {
    try {
      window.localStorage.setItem(STORAGE_KEY, theme);
    } catch {
      // Storage can be unavailable in restricted contexts; query/theme state still works.
    }
  }

  function resolveInitialTheme() {
    const queryTheme = new URLSearchParams(window.location.search).get('theme');
    if (queryTheme === 'light' || queryTheme === 'dark') return queryTheme;
    return readStoredTheme() ||
      (root.dataset.theme === 'dark' ? 'dark' : 'light');
  }

  state.initialTheme = resolveInitialTheme();
  root.dataset.theme = state.initialTheme;

  function escapeCssId(value) {
    return window.CSS && typeof window.CSS.escape === 'function'
      ? window.CSS.escape(value)
      : value.replace(/(["\\])/g, '\\$1');
  }

  function renderLegends(legends) {
    const list = document.querySelector('[data-role="legend-list"]');
    if (!list) throw new Error('Missing [data-role="legend-list"] container');

    list.textContent = '';

    for (const legend of legends) {
      if (!legend.id || typeof legend.text !== 'string') {
        throw new Error(`Invalid legend fixture: ${JSON.stringify(legend)}`);
      }

      const item = document.createElement('article');
      item.className = 'legend-item';
      item.dataset.legendId = legend.id;

      const head = document.createElement('header');
      head.className = 'legend-head';

      const index = document.createElement('span');
      index.className = 'legend-index';
      index.textContent = String(legend.order ?? 0).padStart(2, '0');

      const title = document.createElement('h2');
      title.className = 'legend-title';
      title.textContent = legend.title || legend.id;

      head.append(index, title);

      const text = document.createElement('code');
      text.className = 'legend-text';
      text.dataset.role = 'visible-text';
      text.dataset.legendId = legend.id;
      text.textContent = legend.text;

      const meta = document.createElement('p');
      meta.className = 'legend-meta';
      meta.textContent =
        `字符数 ${Array.from(legend.text).length}；保留 /、*、成对与转义引号等原始符号`;

      const probe = document.createElement('span');
      const probeNumber = String(legend.order ?? 0).padStart(2, '0');
      probe.className = `legend-css-probe legend-css-probe-${probeNumber}`;
      probe.dataset.role = 'css-probe';
      probe.dataset.legendId = legend.id;
      probe.setAttribute('aria-hidden', 'true');

      item.append(head, text, meta, probe);
      list.append(item);
    }
  }

  function loadStylesheet(href, theme) {
    return new Promise((resolve, reject) => {
      const link = document.createElement('link');
      link.rel = 'stylesheet';
      link.type = 'text/css';
      link.href = href;
      link.dataset.proofThemeStylesheet = theme;
      link.addEventListener('load', () => resolve(link), { once: true });
      link.addEventListener('error', () => {
        reject(new Error(`Failed to load theme stylesheet: ${href}`));
      }, { once: true });
      document.head.append(link);
    });
  }

  function updateThemeControls(theme, href) {
    document.querySelectorAll('[data-theme-choice]').forEach((button) => {
      const active = button.dataset.themeChoice === theme;
      button.classList.toggle('is-active', active);
      button.setAttribute('aria-pressed', String(active));
    });

    const status = document.querySelector('[data-role="theme-status"]');
    if (status) {
      const themeLabel = theme === 'light' ? '浅稿（light）' : '深稿（dark）';
      status.innerHTML = '';
      const strong = document.createElement('strong');
      strong.textContent = `当前主题：${themeLabel}`;
      const address = document.createElement('span');
      address.textContent = `　样式响应地址：${href}`;
      status.append(strong, address);
    }

    const badge = document.querySelector('[data-role="viewport-badge"]');
    if (badge) updateViewportBadge(badge);
  }

  function updateViewportBadge(badge) {
    if (!badge) return;
    const narrow = window.matchMedia('(max-width: 760px)').matches;
    badge.textContent =
      `${window.innerWidth}×${window.innerHeight} · ${narrow ? '窄窗条件色（≤760px）' : '宽窗条件色（≥761px）'}`;
  }

  async function applyTheme(theme, { persist = true } = {}) {
    if (theme !== 'light' && theme !== 'dark') {
      throw new Error(`Unknown theme: ${theme}`);
    }
    if (state.theme === theme) {
      root.dataset.theme = theme;
      updateThemeControls(theme, THEME_HREFS[theme]);
      return;
    }

    const href = THEME_HREFS[theme];
    const link = await loadStylesheet(href, theme);

    // Remove the previous theme only after the new response has loaded.
    // The root data-theme is switched in the same task as removal, so old
    // conditional rules cannot keep painting the previous theme.
    document
      .querySelectorAll('link[data-proof-theme-stylesheet]')
      .forEach((oldLink) => {
        if (oldLink !== link) oldLink.remove();
      });

    root.dataset.theme = theme;
    state.theme = theme;
    state.themeHref = href;
    if (persist) writeStoredTheme(theme);
    updateThemeControls(theme, href);

    document.dispatchEvent(new CustomEvent('proof:theme-changed', {
      detail: { theme, href }
    }));
  }

  // Serialize theme transitions so rapid clicks cannot append two competing
  // theme responses or swap data-theme before the previous load settles.
  let themeQueue = Promise.resolve();
  function queueTheme(theme, options = {}) {
    const operation = themeQueue.then(() => applyTheme(theme, options));
    themeQueue = operation.catch(() => {
      // Keep the queue usable after a failed stylesheet response.
    });
    return operation;
  }

  function bindControls() {
    document.querySelectorAll('[data-theme-choice]').forEach((button) => {
      button.addEventListener('click', () => {
        const nextTheme = button.dataset.themeChoice;
        queueTheme(nextTheme).catch((error) => {
          state.error = error.message;
          console.error(error);
          showError(error.message);
        });
      });
    });

    const badge = document.querySelector('[data-role="viewport-badge"]');
    if (badge) {
      window.addEventListener('resize', () => updateViewportBadge(badge), { passive: true });
      updateViewportBadge(badge);
    }
  }

  function showError(message) {
    const region = document.querySelector('[data-role="error-region"]');
    if (!region) return;
    region.hidden = false;
    region.textContent = `加载失败：${message}`;
  }

  async function init() {
    bindControls();

    const legendsPromise = fetch('assets/data/legends.json', { cache: 'no-store' })
      .then((response) => {
        if (!response.ok) throw new Error(`legends.json HTTP ${response.status}`);
        return response.json();
      });

    const themePromise = queueTheme(state.initialTheme, { persist: false });

    try {
      const [legends] = await Promise.all([legendsPromise, themePromise]);
      renderLegends(legends);
      state.ready = true;
      document.documentElement.dataset.proofReady = 'true';
      window.dispatchEvent(new CustomEvent('proof:ready'));
    } catch (error) {
      state.error = error.message;
      console.error(error);
      showError(error.message);
      throw error;
    }
  }

  window.__proofApp = {
    applyTheme: queueTheme,
    getState: () => ({ ...state })
  };

  init().catch(() => {
    // The error region and window.__proofState.error are available to tests.
  });
})();
