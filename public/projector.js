/* The projector moves between slides and streams each slide's annotation.
 *
 * Two invariants keep a late annotation from repainting the wrong slide:
 *   1. Navigating away aborts the previous reader immediately, so the
 *      connection to the old annotation is cut and the server cannot push
 *      its pending tail into this page.
 *   2. Every chunk is checked against the epoch it was requested under. A
 *      chunk whose epoch is no longer active is discarded before it is
 *      counted or rendered, and its reader is cancelled. Rendering only ever
 *      reads the active session.
 */

const HEAD_FALLBACK = 512;
const TAIL_FALLBACK = 32 * 1024;

/** Collapse the padding the source uses so sentence splitting sees real prose. */
function cleanPadding(text) {
  return text
    .replace(/~+/g, ' ')
    .replace(/\.{3,}/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

export function firstSentenceOf(text) {
  const cleaned = cleanPadding(text);
  const match = cleaned.match(/[^.?!。？！]+[.?!。？！]/);
  return match ? match[0].trim() : cleaned.slice(0, 120);
}

export function lastSentenceOf(text) {
  const cleaned = cleanPadding(text);
  const sentences = cleaned.match(/[^.?!。？！]+[.?!。？！]/g);
  return sentences ? sentences[sentences.length - 1].trim() : '';
}

export class Projector {
  constructor({ stage, captionFirst, captionLast, captionStatus, body, meta, fetchImpl }) {
    this.stage = stage;
    this.captionFirst = captionFirst;
    this.captionLast = captionLast;
    this.captionStatus = captionStatus;
    this.body = body;
    this.fetchImpl = fetchImpl ?? ((...args) => globalThis.fetch(...args));
    this.meta = meta;
    this.current = null;
    this.renderedSlide = null;
    this.epoch = 0;
    this.session = null;
    this.sessions = [];
    this.listeners = new Set();
  }

  onChange(listener) {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  notify() {
    for (const listener of this.listeners) {
      try {
        listener(this.snapshot());
      } catch {
        /* a broken observer must not break streaming */
      }
    }
  }

  metaFor(slide) {
    return this.meta?.[slide] ?? { headBytes: HEAD_FALLBACK, totalBytes: HEAD_FALLBACK + TAIL_FALLBACK };
  }

  activeSession() {
    return this.session && this.session.epoch === this.epoch ? this.session : null;
  }

  goTo(slide) {
    if (!this.meta?.[slide]) throw new Error(`unknown slide: ${slide}`);

    const previous = this.session;
    if (previous && previous.status !== 'complete' && previous.status !== 'error') {
      previous.aborted = true;
      previous.abortReason = previous.abortReason ?? 'navigated';
      previous.abortedAt = performance.now();
      previous.status = 'aborted';
      try {
        previous.controller.abort('navigated');
      } catch {
        /* already released */
      }
    }

    this.epoch += 1;
    const epoch = this.epoch;
    const controller = new AbortController();
    const meta = this.metaFor(slide);
    const session = {
      id: `session-${epoch}`,
      epoch,
      slide,
      controller,
      status: 'starting',
      aborted: false,
      abortReason: null,
      error: null,
      deliveredBytes: 0,
      chunkCount: 0,
      headBytes: meta.headBytes,
      totalBytes: meta.totalBytes,
      headText: '',
      tailText: '',
      rawText: '',
      first: '',
      last: '',
      usable: false,
      startedAt: performance.now(),
      usableAt: null,
      completedAt: null,
      abortedAt: null,
    };
    this.session = session;
    this.sessions.push(session);
    this.current = slide;
    this.render();
    this.notify();

    this.run(session).catch((error) => {
      if (error?.name === 'AbortError' || session.aborted) return;
      session.error = String(error?.message ?? error);
      session.status = 'error';
      if (this.activeSession() === session) {
        this.render();
        this.notify();
      }
    });

    return session;
  }

  async run(session) {
    const response = await this.fetchImpl(
      `/api/commentary/${encodeURIComponent(session.slide)}?epoch=${session.epoch}`,
      { signal: session.controller.signal, cache: 'no-store' },
    );

    if (session.epoch !== this.epoch) {
      this.markStale(session, 'stale-before-read');
      try {
        await response.body?.cancel('stale-before-read');
      } catch {
        /* the connection may already be gone */
      }
      this.notify();
      return;
    }

    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    if (!response.body) throw new Error('response has no body');

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    session.status = 'streaming';
    this.notify();

    try {
      while (true) {
        const { value, done } = await reader.read();
        if (session.epoch !== this.epoch) {
          // This chunk was requested under an epoch that is no longer active.
          // Discard it before it is counted or rendered.
          this.markStale(session, 'stale-chunk');
          try {
            await reader.cancel('stale-epoch');
          } catch {
            /* the stream may already be closed */
          }
          this.notify();
          return;
        }
        if (done) break;
        session.chunkCount += 1;
        session.deliveredBytes += value.byteLength;
        session.rawText += decoder.decode(value, { stream: true });
        this.splitSegments(session);
        this.render();
        this.notify();
      }

      const rest = decoder.decode();
      if (rest) session.rawText += rest;
      this.splitSegments(session);
      session.status = 'complete';
      session.completedAt = performance.now();
      this.render();
      this.notify();
    } catch (error) {
      if (error?.name === 'AbortError' || session.aborted) {
        if (!session.aborted) {
          session.aborted = true;
          session.abortReason = 'aborted';
          session.abortedAt = performance.now();
          session.status = 'aborted';
        }
        this.notify();
        return;
      }
      throw error;
    }
  }

  markStale(session, reason) {
    if (session.aborted) return;
    session.aborted = true;
    session.abortReason = reason;
    session.abortedAt = performance.now();
    session.status = 'aborted';
  }

  splitSegments(session) {
    const headBytes = Math.min(session.headBytes, session.deliveredBytes);
    // The source's first segment is exactly `headBytes` ASCII bytes, so a
    // byte boundary maps 1:1 onto a string boundary here.
    session.headText = session.rawText.slice(0, headBytes);
    session.tailText = session.rawText.slice(headBytes);
    session.first = firstSentenceOf(session.headText);
    if (session.deliveredBytes >= session.headBytes && !session.usable) {
      session.usable = true;
      session.usableAt = performance.now();
      if (session.status === 'streaming') session.status = 'head-ready';
    }
    if (session.tailText) session.last = lastSentenceOf(session.tailText);
  }

  snapshot() {
    const active = this.activeSession();
    const view = (session) => ({
      id: session.id,
      epoch: session.epoch,
      slide: session.slide,
      status: session.status,
      aborted: session.aborted,
      abortReason: session.abortReason,
      deliveredBytes: session.deliveredBytes,
      chunkCount: session.chunkCount,
      headBytes: session.headBytes,
      totalBytes: session.totalBytes,
      usable: session.usable,
      first: session.first,
      last: session.last,
      error: session.error,
      startedAt: session.startedAt,
      usableAt: session.usableAt,
      completedAt: session.completedAt,
      abortedAt: session.abortedAt,
    });
    return {
      current: this.current,
      epoch: this.epoch,
      active: active ? view(active) : null,
      sessions: this.sessions.map(view),
      displayed: {
        slide: this.stage?.dataset?.slide ?? null,
        captionFirst: this.captionFirst?.textContent ?? '',
        captionLast: this.captionLast?.textContent ?? '',
        status: this.captionStatus?.textContent ?? '',
      },
    };
  }

  render() {
    const session = this.activeSession();
    const meta = this.metaFor(this.current);

    if (this.stage && this.renderedSlide !== this.current) {
      this.renderedSlide = this.current;
      this.stage.dataset.slide = this.current;
      const title = this.current === 'old-slide' ? '旧片' : '新片';
      const accent = this.current === 'old-slide' ? '#8a6d3b' : '#2f6f62';
      this.stage.innerHTML = `
        <svg viewBox="0 0 960 540" role="img" aria-label="${title}基础图" class="base">
          <defs>
            <linearGradient id="sky" x1="0" y1="0" x2="1" y2="1">
              <stop offset="0" stop-color="${accent}" stop-opacity="0.92"/>
              <stop offset="1" stop-color="#0c1412" stop-opacity="0.96"/>
            </linearGradient>
          </defs>
          <rect width="960" height="540" fill="#0c1412"/>
          <rect width="960" height="540" fill="url(#sky)"/>
          <circle cx="760" cy="118" r="76" fill="#f4efe6" fill-opacity="0.16"/>
          <circle cx="760" cy="118" r="44" fill="#f4efe6" fill-opacity="0.3"/>
          <path d="M0 410 L150 300 L300 380 L470 250 L650 380 L820 290 L960 360 L960 540 L0 540 Z"
            fill="#0a0f0e" fill-opacity="0.55"/>
          <text x="56" y="88" fill="#f4efe6" font-size="30" font-weight="700">${title}</text>
        </svg>`;
    }

    if (!session) return;

    if (this.captionFirst) {
      this.captionFirst.textContent = session.first || '等待首段…';
    }
    if (this.captionLast) {
      this.captionLast.textContent =
        session.last || (session.deliveredBytes >= session.headBytes ? '尾段未到位' : '');
    }
    if (this.captionStatus) {
      const state =
        session.status === 'complete'
          ? '完整'
          : session.aborted
            ? `已中止（${session.abortReason}）`
            : session.deliveredBytes >= meta.headBytes
              ? '首段就绪，等待尾段'
              : '读取中';
      this.captionStatus.textContent = `${this.current} · ${state} · ${session.deliveredBytes}/${meta.totalBytes} 字节`;
    }
    if (this.body) {
      this.body.textContent = session.rawText ? session.rawText.replace(/~+/g, '') : '';
    }
  }

  destroy() {
    const session = this.session;
    if (session && !session.aborted && session.status !== 'complete') {
      this.markStale(session, 'destroyed');
      try {
        session.controller.abort('destroyed');
      } catch {
        /* already released */
      }
    }
    this.epoch += 1;
    this.session = null;
    this.listeners.clear();
  }

  waitFor(predicate, { timeout = 4000, interval = 10 } = {}) {
    const started = performance.now();
    return new Promise((resolve, reject) => {
      const tick = () => {
        let value;
        try {
          value = predicate(this);
        } catch (error) {
          reject(error);
          return;
        }
        if (value) {
          resolve(value);
          return;
        }
        if (performance.now() - started > timeout) {
          reject(new Error(`timed out after ${timeout}ms waiting for condition`));
          return;
        }
        setTimeout(tick, interval);
      };
      tick();
    });
  }

  whenUsable(epoch) {
    return this.waitFor((p) => {
      const s = p.activeSession();
      return s && s.epoch === epoch && s.usable;
    });
  }

  whenSettled(epoch) {
    return this.waitFor((p) => {
      const s = p.sessions.find((entry) => entry.epoch === epoch);
      return s && ['complete', 'aborted', 'error'].includes(s.status);
    });
  }

  whenComplete(epoch) {
    return this.waitFor((p) => {
      const s = p.sessions.find((entry) => entry.epoch === epoch);
      return s && s.status === 'complete';
    });
  }
}
