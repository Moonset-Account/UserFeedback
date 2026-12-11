// Latest-request-wins batch selection.
//
// The bug being guarded: two release batches fetched concurrently, and a slow
// response for batch A arriving after batch B's fast response overwrote the
// newer selection. Here every select() call gets a monotonically increasing
// token; a response is only committed when its token still equals the
// controller's current token. Stale responses are discarded, and the export
// path reads the committed batch only.

export function createBatchController({ loadBatch, now = () => Date.now() }) {
  if (typeof loadBatch !== "function") {
    throw new TypeError("loadBatch must be a function");
  }

  let token = 0;
  let state = {
    status: "idle",
    requestedId: null,
    batch: null,
    committedToken: 0,
    error: null,
    lastDiscarded: null,
    committedAt: null,
  };
  const listeners = new Set();

  function emit() {
    for (const listener of listeners) listener(snapshot());
  }

  function snapshot() {
    return { ...state, batch: state.batch };
  }

  function subscribe(listener) {
    listeners.add(listener);
    return () => listeners.delete(listener);
  }

  async function select(id) {
    const myToken = ++token;
    state = {
      ...state,
      status: "loading",
      requestedId: id,
      error: null,
    };
    emit();

    try {
      const batch = await loadBatch(id, myToken);
      if (myToken !== token) {
        state = { ...state, lastDiscarded: { id, token: myToken } };
        emit();
        return { applied: false, batch };
      }
      if (!batch) throw new Error(`unknown batch: ${String(id)}`);
      state = {
        ...state,
        status: "ready",
        batch,
        committedToken: myToken,
        committedAt: now(),
        error: null,
      };
      emit();
      return { applied: true, batch };
    } catch (error) {
      if (myToken !== token) {
        state = { ...state, lastDiscarded: { id, token: myToken } };
        emit();
        return { applied: false, error };
      }
      state = { ...state, status: "error", batch: null, error };
      emit();
      return { applied: false, error };
    }
  }

  // Exact selected-batch events, or throw. Callers must never export a
  // half-loaded or stale batch.
  function committedEvents() {
    if (state.status !== "ready" || !state.batch) {
      throw new Error("no committed batch to export");
    }
    return state.batch.events;
  }

  return {
    select,
    subscribe,
    snapshot,
    committedEvents,
    get token() {
      return token;
    },
  };
}
