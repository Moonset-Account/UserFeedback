import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { dirname, extname, join, normalize, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

export const HEAD_BYTES = 512;
export const TAIL_BYTES = 32 * 1024;
export const TOTAL_BYTES = HEAD_BYTES + TAIL_BYTES;

const HERE = dirname(fileURLToPath(import.meta.url));
const PUBLIC_DIR = join(HERE, 'public');

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.ico': 'image/x-icon',
};

/** Pad an ASCII string to an exact byte length with trailing spaces. */
function padTo(text, bytes) {
  const length = Buffer.byteLength(text, 'utf8');
  if (length > bytes) {
    throw new Error(`template is ${length} bytes, cannot fit in ${bytes}`);
  }
  return text + ' '.repeat(bytes - length);
}

/**
 * Build a deterministic two-segment annotation:
 *   head = exactly 512 bytes, tail = exactly 32768 bytes, total 33280.
 * The payload is ASCII so a byte count is unambiguous.
 */
export function buildAnnotations() {
  const make = (tag) => {
    const first = `${tag}-FIRST-SENTENCE.`;
    const head = padTo(`${first} ${tag} head context.`, HEAD_BYTES);
    const last = `${tag}-LAST-SENTENCE.`;
    // One leading space + prose + one space + `last` must land on exactly 32 KiB.
    const tailProse = `${tag} body detail.`.padEnd(
      TAIL_BYTES - last.length - 2,
      ' ',
    );
    const tail = ` ${tailProse} ${last}`;
    if (tail.length !== TAIL_BYTES) {
      throw new Error(`tail is ${tail.length} bytes, expected ${TAIL_BYTES}`);
    }
    return {
      slide: tag === 'OLD' ? 'old-slide' : 'new-slide',
      tag,
      head,
      tail,
      full: head + tail,
      firstSentence: first,
      lastSentence: last,
      headBytes: HEAD_BYTES,
      tailBytes: TAIL_BYTES,
      totalBytes: TOTAL_BYTES,
    };
  };
  return {
    'old-slide': make('OLD'),
    'new-slide': make('NEW'),
  };
}

function json(res, status, payload) {
  const body = JSON.stringify(payload, null, 2);
  res.writeHead(status, {
    'Content-Type': MIME['.json'],
    'Cache-Control': 'no-store',
    'Content-Length': Buffer.byteLength(body),
  });
  res.end(body);
}

/**
 * Start the local static + annotation server.
 *
 * The annotation endpoint streams on one HTTP response:
 *   - first segment: 512 bytes, sent immediately;
 *   - second segment: 32 KiB, only sent once a separate release event happens
 *     (or immediately for slides whose gate is already open).
 *
 * The server records bytes it actually wrote, whether the client closed the
 * connection, and whether a release tried to write to a closed response.
 */
export function startServer({ port = 0, host = '127.0.0.1' } = {}) {
  const annotations = buildAnnotations();
  const initialGates = { 'old-slide': false, 'new-slide': true };
  let gates = { ...initialGates };
  let requestCounter = 0;
  let requests = [];
  let held = new Map(); // slide -> Set<() => void>
  let releaseEvents = [];

  const requestRecords = () =>
    requests.map(({ res, ...record }) => ({ ...record }));

  function stats() {
    return {
      annotations: Object.fromEntries(
        Object.entries(annotations).map(([slide, a]) => [
          slide,
          { headBytes: a.headBytes, tailBytes: a.tailBytes, totalBytes: a.totalBytes },
        ]),
      ),
      gates: { ...gates },
      requests: requestRecords(),
      releaseEvents: releaseEvents.map((event) => ({ ...event })),
      activeRequests: requests.filter((r) => !r.completed && !r.closed).length,
      held: [...held.entries()].map(([slide, set]) => ({ slide, count: set.size })),
    };
  }

  function handleAnnotation(req, res, slide) {
    const annotation = annotations[slide];
    if (!annotation) {
      json(res, 404, { error: `unknown slide: ${slide}` });
      return;
    }

    const record = {
      id: `req-${++requestCounter}`,
      slide,
      startedAt: Date.now(),
      headBytes: 0,
      tailBytes: 0,
      completed: false,
      closed: false,
      tailSuppressed: false,
      closedAt: null,
      completedAt: null,
      res,
    };
    requests.push(record);

    res.writeHead(200, {
      'Content-Type': 'text/plain; charset=utf-8',
      'Cache-Control': 'no-store',
      'Transfer-Encoding': 'chunked',
      Connection: 'close',
    });

    let finished = false;
    const finish = () => {
      if (finished) return;
      finished = true;
      record.completed = true;
      record.completedAt = Date.now();
      res.end();
    };

    const sendTail = () => {
      if (finished) return;
      if (record.closed || res.destroyed || res.writableEnded) {
        record.tailSuppressed = true;
        return;
      }
      res.write(annotation.tail);
      record.tailBytes = annotation.tail.length;
      finish();
    };

    const hold = () => {
      const set = held.get(slide) ?? new Set();
      set.add(pending);
      held.set(slide, set);
    };

    const pending = {
      record,
      release: sendTail,
      discard: () => {
        record.tailSuppressed = true;
        try {
          res.destroy();
        } catch {
          /* already gone */
        }
      },
    };

    res.on('close', () => {
      record.closed = true;
      record.closedAt = Date.now();
      if (!record.tailBytes) record.tailSuppressed = !record.completed;
      held.get(slide)?.delete(pending);
      finished = true;
    });

    res.write(annotation.head);
    record.headBytes = annotation.head.length;

    if (gates[slide]) {
      setTimeout(sendTail, 12);
    } else {
      hold();
    }
  }

  function release(slide) {
    if (!(slide in gates)) return { error: `unknown slide: ${slide}`, status: 404 };
    const wasOpen = gates[slide];
    gates[slide] = true;
    const pendingTails = [...(held.get(slide) ?? [])];
    held.delete(slide);
    const event = { slide, at: Date.now(), released: pendingTails.length, alreadyOpen: wasOpen };
    releaseEvents.push(event);
    for (const pending of pendingTails) pending.release();
    return { status: 200, body: event };
  }

  function reset() {
    // A reset ends the exercise; it is not a release event. Drop held tails
    // without sending them and close their connections.
    for (const set of held.values()) {
      for (const pending of set) pending.discard();
    }
    held = new Map();
    gates = { ...initialGates };
    requests = [];
    releaseEvents = [];
    requestCounter = 0;
  }

  async function serveStatic(req, res, pathname) {
    let relative;
    try {
      relative = decodeURIComponent(pathname);
    } catch {
      json(res, 400, { error: 'bad path encoding' });
      return;
    }
    if (relative === '/' || relative === '') relative = '/index.html';
    const target = normalize(join(PUBLIC_DIR, relative));
    if (!target.startsWith(PUBLIC_DIR)) {
      json(res, 403, { error: 'outside public directory' });
      return;
    }
    try {
      const body = await readFile(target);
      const ext = extname(target).toLowerCase();
      res.writeHead(200, {
        'Content-Type': MIME[ext] ?? 'application/octet-stream',
        'Cache-Control': 'no-store',
        'Content-Length': body.length,
      });
      res.end(body);
    } catch (error) {
      if (error.code === 'ENOENT') {
        json(res, 404, { error: 'not found' });
      } else {
        json(res, 500, { error: 'read failed' });
      }
    }
  }

  async function handler(req, res) {
    const url = new URL(req.url, 'http://127.0.0.1');
    const pathname = url.pathname;

    if (pathname === '/api/annotations' && req.method === 'GET') {
      json(res, 200, annotations);
      return;
    }
    if (pathname === '/api/stats' && req.method === 'GET') {
      json(res, 200, stats());
      return;
    }
    if (pathname === '/api/gate' && req.method === 'GET') {
      json(res, 200, { gates: { ...gates } });
      return;
    }
    if (pathname === '/api/reset' && req.method === 'POST') {
      reset();
      json(res, 200, { ok: true, gates: { ...gates } });
      return;
    }

    const releaseMatch = pathname.match(/^\/api\/gate\/([^/]+)\/release$/);
    if (releaseMatch && req.method === 'POST') {
      const result = release(releaseMatch[1]);
      json(res, result.status, result.body ?? { error: result.error });
      return;
    }

    const streamMatch = pathname.match(/^\/api\/commentary\/([^/]+)$/);
    if (streamMatch && req.method === 'GET') {
      handleAnnotation(req, res, streamMatch[1]);
      return;
    }

    if (pathname.startsWith('/api/')) {
      json(res, 404, { error: 'unknown api route' });
      return;
    }

    if (req.method !== 'GET' && req.method !== 'HEAD') {
      json(res, 405, { error: 'method not allowed' });
      return;
    }

    await serveStatic(req, res, pathname);
  }

  const server = createServer((req, res) => {
    handler(req, res).catch((error) => {
      if (!res.headersSent) json(res, 500, { error: String(error) });
      else res.destroy();
    });
  });

  return new Promise((resolvePromise, reject) => {
    server.once('error', reject);
    server.listen(port, host, () => {
      server.off('error', reject);
      const address = server.address();
      const actualPort = typeof address === 'object' && address ? address.port : port;
      resolvePromise({
        server,
        port: actualPort,
        url: `http://${host}:${actualPort}`,
        annotations,
        stats,
        release,
        reset,
        close: () =>
          new Promise((done) => {
            server.close(() => done());
            // Tests and the browser both use keep-alive; without this, close()
            // waits on idle sockets forever.
            server.closeAllConnections?.();
          }),
      });
    });
  });
}

const invokedDirectly =
  process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url);

if (invokedDirectly) {
  const argPort = process.argv[2] ? Number(process.argv[2]) : Number(process.env.PORT ?? 4173);
  startServer({ port: Number.isFinite(argPort) ? argPort : 4173 }).then((app) => {
    console.log(`放映页: ${app.url}/`);
    console.log(`浏览器自检: ${app.url}/tests.html`);
    console.log('Ctrl+C 停止。');
  });
}

export { pathToFileURL };
