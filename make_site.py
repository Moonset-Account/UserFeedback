"""Generate the static public pages.

Each revision page contains a single <img> whose srcset offers the public 1x
and 2x PNG with density descriptors. The browser itself performs the
selection against devicePixelRatio; there is no JavaScript fetch of both
candidates and no runtime swapping. The inline script only observes and
reports which resource the browser chose (currentSrc).
"""

from __future__ import annotations

import os

from build_fixtures import SITE_DIR

PAGE_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>公开页 · {revision}</title>
<link rel="icon" href="data:,">
<style>
  body {{ font-family: -apple-system, system-ui, sans-serif; margin: 2rem; }}
  figure {{ margin: 0 0 1rem; }}
  img {{ border: 1px solid #888; image-rendering: auto; }}
  code {{ background: #f2f2f2; padding: 0.1rem 0.3rem; border-radius: 4px; }}
  #status {{ margin-top: 0.75rem; font-size: 0.95rem; }}
</style>
</head>
<body>
<h1>公开图像 · {revision}</h1>
<figure>
  <img id="proof"
       src="assets/{revision}/proof@1x.png"
       srcset="assets/{revision}/proof@1x.png 1x,
               assets/{revision}/proof@2x.png 2x"
       width="48" height="48"
       alt="合成公开图（{revision}）">
</figure>
<div id="status">等待图像选择…</div>
<script>
(function () {{
  var img = document.getElementById('proof');
  var status = document.getElementById('status');
  function report() {{
    status.textContent =
      'devicePixelRatio=' + window.devicePixelRatio +
      '；currentSrc=' + (img.currentSrc || img.src) +
      '；complete=' + img.complete;
    window.__selection = {{
      dpr: window.devicePixelRatio,
      currentSrc: img.currentSrc || img.src,
      naturalWidth: img.naturalWidth,
      naturalHeight: img.naturalHeight,
      complete: img.complete
    }};
  }}
  img.addEventListener('load', report);
  img.addEventListener('error', function () {{
    status.textContent = '图像加载失败: ' + (img.currentSrc || img.src);
  }});
  if (img.complete) {{ report(); }}
}}());
</script>
</body>
</html>
"""

INDEX_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>密度选择本地验证入口</title>
<link rel="icon" href="data:,">
<style>
  body {{ font-family: -apple-system, system-ui, sans-serif; margin: 2rem; }}
  li {{ margin: 0.5rem 0; }}
</style>
</head>
<body>
<h1>本地静态入口</h1>
<p>两代修订页面均由浏览器依据设备密度在公开 1x / 2x PNG 之间自行选择：</p>
<ul>
  <li><a href="rev-a.html">修订 A 公开页（rev-a.html）</a></li>
  <li><a href="rev-b.html">修订 B 公开页（rev-b.html）</a></li>
</ul>
<p>无头验证通过 <code>run_tests.py</code> 启动，手动核验见 <code>README.md</code>。</p>
</body>
</html>
"""


def write_pages() -> None:
    os.makedirs(SITE_DIR, exist_ok=True)
    for revision in ("rev-a", "rev-b"):
        path = os.path.join(SITE_DIR, f"{revision}.html")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(PAGE_TEMPLATE.format(revision=revision))
    with open(os.path.join(SITE_DIR, "index.html"), "w", encoding="utf-8") as handle:
        handle.write(INDEX_TEMPLATE)


if __name__ == "__main__":
    write_pages()
    print("pages written under", SITE_DIR)
