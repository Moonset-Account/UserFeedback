import test from "node:test";
import assert from "node:assert/strict";
import { once } from "node:events";

// Import the server factory with an ephemeral port so tests never collide.
process.env.PORT = "0";
const { createServer, clampDelay } = await import("../server.mjs");

async function withServer(fn) {
  const server = createServer();
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const address = server.address();
  const base = `http://127.0.0.1:${address.port}/`;
  try {
    await fn(base, server);
  } finally {
    server.close();
    await once(server, "close");
  }
}

test("static index and modules are served from localhost over HTTP", async () => {
  await withServer(async (base) => {
    for (const path of ["", "app.mjs", "lib/ics.mjs", "data/batches.mjs", "style.css"]) {
      const res = await fetch(base + path);
      assert.equal(res.status, 200, `GET ${path}`);
      assert.ok((res.headers.get("content-type") ?? "").length > 0);
    }
    const html = await (await fetch(base)).text();
    assert.ok(html.includes("公开活动日程"));
  });
});

test("/api/batches lists two public batches with no internal fields", async () => {
  await withServer(async (base) => {
    const res = await fetch(`${base}api/batches`);
    assert.equal(res.status, 200);
    const body = await res.json();
    assert.equal(body.batches.length, 2);
    const raw = JSON.stringify(body);
    assert.equal(raw.includes("organizerDossier"), false);
    assert.equal(raw.includes("INT-"), false);
    assert.equal(raw.includes("筹备人"), false);
  });
});

test("/api/batch?view=public serves only whitelisted public fields", async () => {
  await withServer(async (base) => {
    const res = await fetch(`${base}api/batch?id=batch-2026-12-11&view=public`);
    assert.equal(res.status, 200);
    const batch = await res.json();
    for (const event of batch.events) {
      assert.equal("organizerDossier" in event, false);
    }
    const raw = JSON.stringify(batch);
    for (const token of ["INT-B-REVIEW-ONLY", "INT-B-CATERING", "筹备人丙", "SUMMARY:场次标题"]) {
      assert.equal(raw.includes(token), false, `leaked ${token}`);
    }
  });
});

test("/api/batch rejects an unknown batch id with 404", async () => {
  await withServer(async (base) => {
    const res = await fetch(`${base}api/batch?id=dropped-batch`);
    assert.equal(res.status, 404);
  });
});

test("/api/batch honours a bounded delay for the race demo", async () => {
  await withServer(async (base) => {
    const started = Date.now();
    const res = await fetch(`${base}api/batch?id=batch-2026-12-05&view=public&delay=120`);
    assert.equal(res.status, 200);
    assert.ok(Date.now() - started >= 100);
  });
  // Clamping is verified directly so the suite does not idle for seconds.
  assert.equal(clampDelay("999999"), 2000);
  assert.equal(clampDelay("-5"), 0);
  assert.equal(clampDelay("abc"), 0);
  assert.equal(clampDelay("120"), 120);
});

test("path traversal outside the public root is refused", async () => {
  await withServer(async (base) => {
    for (const probe of ["../server.mjs", "../../etc/passwd", "%2e%2e/server.mjs"]) {
      const res = await fetch(base + probe);
      assert.ok([403, 404].includes(res.status), `${probe} -> ${res.status}`);
      const text = await res.text();
      assert.equal(text.includes("createServer"), false);
    }
  });
});

test("only GET/HEAD are accepted on the static route", async () => {
  await withServer(async (base) => {
    const res = await fetch(base, { method: "POST" });
    assert.equal(res.status, 405);
  });
});

test("exported bytes fetched end-to-end are byte-clean and unfold-exact", async () => {
  await withServer(async (base) => {
    // Simulate the page: fetch the public batch, serialise, fold, verify.
    const batch = await (await fetch(`${base}api/batch?id=batch-2026-12-11&view=public`)).json();
    const mod = await import("../public/lib/ics.mjs");
    const text = mod.serializeCalendar(batch.events);
    const inspection = mod.inspectText(text);
    assert.deepEqual(inspection.violations, []);
    assert.ok(inspection.maxOctets <= 75);
    const parsed = mod.parseCalendar(text);
    const byUid = new Map(parsed.events.map((e) => [e.props.UID.value, e]));
    for (const source of batch.events) {
      const identity = mod.eventIdentity(byUid.get(source.uid));
      assert.equal(identity.summary, source.summary);
    }
    assert.equal(text.includes("INT-"), false);
    assert.equal(text.includes("该行只是筹备人手记"), false);
  });
});
