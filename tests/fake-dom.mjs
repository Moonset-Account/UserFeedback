/** Minimal stand-ins for the handful of DOM nodes the Projector touches. */

export function makeTextNode(initial = '—') {
  return { textContent: initial, dataset: {}, innerHTML: '' };
}

export function makeStage() {
  return { dataset: {}, innerHTML: '' };
}

export function makeHarness(ProjectorCtor, { meta, fetchImpl } = {}) {
  const stage = makeStage();
  const captionFirst = makeTextNode();
  const captionLast = makeTextNode();
  const captionStatus = makeTextNode();
  const body = makeTextNode('');
  const projector = new ProjectorCtor({
    stage,
    captionFirst,
    captionLast,
    captionStatus,
    body,
    meta,
    fetchImpl,
  });
  return { projector, stage, captionFirst, captionLast, captionStatus, body };
}

/**
 * A fetch stub whose response body the test pushes into by hand.
 *
 * `honorAbort: true` mirrors real fetch: aborting the request errors the body
 * stream, so a pending read rejects. `honorAbort: false` models the race where
 * a chunk is already buffered on the connection: it is delivered even after the
 * caller aborted, which is exactly what the epoch guard has to survive.
 */
export function controllableFetch({ honorAbort = true } = {}) {
  const calls = [];

  const fetchImpl = async (url, init = {}) => {
    const call = { url, aborted: false, queued: 0, cancelReason: null, closed: false };
    const encoder = new TextEncoder();

    const stream = new ReadableStream({
      start(controller) {
        call.pushText = (text) => {
          if (call.closed) return false;
          controller.enqueue(encoder.encode(text));
          return true;
        };
        call.pushTail = (text) => {
          if (call.closed) return false;
          controller.enqueue(encoder.encode(text));
          return true;
        };
        call.close = () => {
          if (call.closed) return;
          call.closed = true;
          controller.close();
        };
        call.fail = (error) => {
          if (call.closed) return;
          call.closed = true;
          controller.error(error);
        };
      },
      cancel(reason) {
        call.cancelReason = reason;
        call.closed = true;
      },
    });

    calls.push(call);

    if (init.signal) {
      const onAbort = () => {
        call.aborted = true;
        if (honorAbort) call.fail(new DOMException('aborted', 'AbortError'));
      };
      if (init.signal.aborted) onAbort();
      else init.signal.addEventListener('abort', onAbort, { once: true });
    }

    return new Response(stream, {
      status: 200,
      headers: { 'Content-Type': 'text/plain; charset=utf-8' },
    });
  };

  fetchImpl.calls = calls;
  fetchImpl.callFor = (slide) => calls.find((call) => call.url.includes(`/api/commentary/${slide}`));
  return fetchImpl;
}

export const tick = (ms = 0) => new Promise((resolve) => setTimeout(resolve, ms));

/** Pad/truncate to an exact ASCII byte count, the way the test source does. */
export function asciiBytes(text, bytes, pad = '~') {
  return text.padEnd(bytes, pad).slice(0, bytes);
}
