"""Headless Chrome runner for real cold-load density selection.

Each launch uses a brand-new temporary user-data-dir plus the server's
no-store headers, so every run is a cold start with an empty cache. Chrome's
``--force-device-scale-factor`` sets devicePixelRatio. A generated probe page
writes its observed selection into a stable DOM element which ``--dump-dom``
returns after the image load settles. No external URLs are ever requested.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.parse

from build_fixtures import SITE_DIR

CHROME_CANDIDATES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
)

PROBE_DIR = os.path.join(SITE_DIR, "_probe")

PROBE_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>probe</title><link rel="icon" href="data:,"></head>
<body>
<img id="proof"
     src="../assets/{revision}/proof@1x.png"
     srcset="../assets/{revision}/proof@1x.png 1x,
             ../assets/{revision}/proof@2x.png 2x"
     width="48" height="48" alt="probe">
<pre id="probe-out">PENDING</pre>
<script>
(function () {{
  var img = document.getElementById('proof');
  var out = document.getElementById('probe-out');
  function emit() {{
    var data = {{
      dpr: window.devicePixelRatio,
      currentSrc: img.currentSrc || img.src,
      naturalWidth: img.naturalWidth,
      naturalHeight: img.naturalHeight,
      complete: img.complete
    }};
    out.textContent = 'PROBE_JSON=' + JSON.stringify(data);
  }}
  img.addEventListener('load', emit);
  img.addEventListener('error', function () {{
    out.textContent = 'PROBE_JSON=' + JSON.stringify({{error: 'load failed',
      currentSrc: img.currentSrc || img.src}});
  }});
  emit();
}}());
</script>
</body>
</html>
"""


def find_chrome() -> str | None:
    for candidate in CHROME_CANDIDATES:
        if os.path.exists(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return shutil.which("chrome") or shutil.which("chromium") or None


def write_probe(revision: str, dpr: float) -> str:
    os.makedirs(PROBE_DIR, exist_ok=True)
    name = f"probe-{revision}-{str(dpr).replace('.', '_')}.html"
    path = os.path.join(PROBE_DIR, name)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(PROBE_TEMPLATE.format(revision=revision))
    return name


def cleanup_probes() -> None:
    if os.path.isdir(PROBE_DIR):
        shutil.rmtree(PROBE_DIR)


def cold_load(base_url: str, revision: str, dpr: float, chrome_path: str) -> dict:
    """Perform exactly one fresh-profile cold load.

    Retrying inside this method would issue additional image requests and
    invalidate the "one PNG body per cold load" server-log assertion, so the
    contract is deliberately a single launch.
    """
    probe_name = write_probe(revision, dpr)
    url = f"{base_url}/_probe/{urllib.parse.quote(probe_name)}"
    profile_dir = tempfile.mkdtemp(prefix="density-probe-")
    try:
        cmd = [
            chrome_path,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-background-networking",
            "--disable-sync",
            "--metrics-recording-only",
            f"--force-device-scale-factor={dpr}",
            "--virtual-time-budget=8000",
            f"--user-data-dir={profile_dir}",
            "--dump-dom",
            url,
        ]
        started = time.monotonic()
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=60, check=False
        )
        elapsed = time.monotonic() - started
        if proc.returncode != 0:
            raise RuntimeError(
                f"chrome exited {proc.returncode}: {proc.stderr.strip()[:400]}"
            )
        match = re.search(r"PROBE_JSON=(\{.*\})</pre>", proc.stdout, re.S)
        if not match:
            raise RuntimeError(
                "probe marker missing from dumped DOM; head output: "
                + proc.stdout[:300]
            )
        import json

        data = json.loads(match.group(1))
        if not data.get("complete") or "error" in data:
            raise RuntimeError(f"unsettled probe result: {data}")
        data["elapsed_seconds"] = round(elapsed, 3)
        return data
    finally:
        shutil.rmtree(profile_dir, ignore_errors=True)
