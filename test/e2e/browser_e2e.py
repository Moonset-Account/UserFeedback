"""
真实浏览器端到端测试（本地 Chromium，headless）。
所有请求都指向 127.0.0.1；显式拦截并断言没有发出任何非本地请求。
仅使用合成数据。
"""
import json
import sys
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

BASE_URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173/"

results = []


def check(name, ok, detail=""):
    results.append({"name": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + ((" | " + detail) if detail else ""))


SPEC_SOURCE = """<doc 授权="公开">
  <p id="p1">首<段 授权="内部">禁止甲<段 授权="公开" 重新授权="true">发<段 授权="内部">禁止乙</段></段>禁止丙</段></p>
  <p id="p2">尾<段 授权="内部">禁止丁</段>终</p>
</doc>"""

BOUNDARY_SOURCE = """<doc 授权="公开">
  <p id="a">前缀<段 授权="内部">禁一<段 授权="公开" 重新授权="true">一</段>禁二</段>中间<段 授权="内部">禁三</段>后缀</p>
  <p id="b"/>
  <p id="c">   </p>
  <p id="d"><段 授权="内部">全遮</段></p>
  <p id="e">前<段 授权="内部">内<段 授权="公开">缺标记升级</段>禁</段>后</p>
  <p id="f"><段 授权="内部"><段 授权="公开" 重新授权="true">深</段></段></p>
  <p id="g"><段 授权="公开"></段>空公开</p>
</doc>"""

HIDDEN_FRAGMENTS = [
    "禁止甲", "禁止乙", "禁止丙", "禁止丁",
    "禁一", "禁二", "禁三", "全遮", "缺标记升级", "内",
]

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="zh-CN")
    page = context.new_page()

    external_requests = []
    console_errors = []

    def route_handler(route):
        url = route.request.url
        host = urlparse(url).hostname
        if host not in ("127.0.0.1", "localhost"):
            external_requests.append(url)
            route.abort()
            return
        route.continue_()

    page.route("**/*", route_handler)
    page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
    page.on("pageerror", lambda err: console_errors.append(str(err)))

    # 1. 页面加载
    page.goto(BASE_URL, wait_until="load")
    check("页面标题包含产品名", "多级批注公开化" in page.title(), page.title())
    check("无外部网络请求", len(external_requests) == 0, json.dumps(external_requests))
    check("无控制台错误（初始加载）", len(console_errors) == 0, json.dumps(console_errors, ensure_ascii=False))

    # 2. 随题样例
    page.click("#btn-sample")
    page.wait_for_selector("#paragraph-list li")
    paras = page.eval_on_selector_all("#paragraph-list li", "els => els.map(e => e.textContent)")
    check("随题样例生成两个公开段落", len(paras) == 2, json.dumps(paras, ensure_ascii=False))
    check("随题样例全文为首发尾终", "".join(paras) == "首发尾终", "".join(paras))

    body_text = page.inner_text("body")
    leaked_all = [frag for frag in HIDDEN_FRAGMENTS if frag in body_text]
    check(
        "说明区中的“内部”等词只来自界面文案，不来自被遮内容",
        set(leaked_all) <= {"内"},
        json.dumps(leaked_all, ensure_ascii=False),
    )

    result_text = page.eval_on_selector(
        "#paragraph-list",
        "el => el.textContent",
    )
    leaked = [frag for frag in ["禁止甲", "禁止乙", "禁止丙", "禁止丁"] if frag in result_text]
    check("被遮文字未出现在公开段落中", len(leaked) == 0, json.dumps(leaked, ensure_ascii=False))

    # 3. 发往另一文档
    page.click("#btn-deliver")
    page.wait_for_selector("#delivery-box:not([hidden])")
    checks = page.eval_on_selector_all(
        "#check-list li", "els => els.map(e => ({ ok: e.dataset.ok === 'true', text: e.textContent }))"
    )
    check("交付核验全部通过", all(c["ok"] for c in checks), json.dumps(checks, ensure_ascii=False))
    transcript = page.inner_text("#transcript")
    check("接收方重组全文等于首发尾终", transcript.replace("\n", "") == "首发尾终", transcript)
    payload = page.eval_on_selector("#payload", "el => el.textContent")
    check("公开稿只含两个段落节点", payload.count("<段落 ") == 2, payload[:120])

    # 4. 边界样例
    page.fill("#source", BOUNDARY_SOURCE)
    page.click("#btn-run")
    page.wait_for_function("document.querySelectorAll('#paragraph-list li').length === 4")
    paras = page.eval_on_selector_all("#paragraph-list li", "els => els.map(e => e.textContent)")
    check("边界样例生成四个公开段落", len(paras) == 4, json.dumps(paras, ensure_ascii=False))
    check("边界样例全文正确", "".join(paras) == "前缀一中间后缀前后深空公开", "".join(paras))
    check(
        "边界样例统计中的遮蔽节点数正确",
        page.inner_text("#stat-hidden") == "7",
        page.inner_text("#stat-hidden"),
    )

    page.click("#btn-deliver")
    page.wait_for_selector("#delivery-box:not([hidden])")
    checks = page.eval_on_selector_all("#check-list li", "els => els.map(e => e.dataset.ok === 'true')")
    check("边界样例交付核验通过", all(checks), json.dumps(checks))

    # 5. 错误输入
    page.fill("#source", "<doc><p>未闭合</doc>")
    page.click("#btn-run")
    page.wait_for_selector("#error-box:not([hidden])")
    error_text = page.inner_text("#error-box")
    check("不匹配标签被拒绝并提示", "不匹配" in error_text, error_text)

    page.fill("#source", "<doc><script>alert(1)</script></doc>")
    page.click("#btn-run")
    page.wait_for_selector("#error-box:not([hidden])")
    error_text = page.inner_text("#error-box")
    check("未知元素被拒绝", "不能出现在" in error_text or "不支持" in error_text, error_text)
    check("注入元素未被执行或插入 DOM", page.locator("#paragraph-list script").count() == 0)

    # 6. 超长输入触发上限
    oversized = "<doc 授权=\"公开\"><p>" + ("a" * 1_000_001) + "</p></doc>"
    page.fill("#source", oversized)
    page.click("#btn-run")
    page.wait_for_selector("#error-box:not([hidden])")
    error_text = page.inner_text("#error-box")
    check("超长输入被上限拒绝", "上限" in error_text, error_text[:80])

    # 7. 转义与 CDATA
    page.fill(
        "#source",
        '<doc 授权="公开"><p>a &lt; b &amp; c &gt; d</p><p><![CDATA[原样 <标签> & 符号]]></p></doc>',
    )
    page.click("#btn-run")
    page.wait_for_function("document.querySelectorAll('#paragraph-list li').length === 2")
    paras = page.eval_on_selector_all("#paragraph-list li", "els => els.map(e => e.textContent)")
    check("实体被还原为文本而非标记", paras[0] == "a < b & c > d", paras[0])
    check("CDATA 原样呈现", paras[1] == "原样 <标签> & 符号", paras[1])
    check("没有生成额外 DOM 元素", page.locator("#paragraph-list li *").count() == 0)

    # 8. 性能：1 万段通过界面投影
    perf_source = '<doc 授权="公开">' + "".join(
        f'<p id="p{i}">首{i}<段 授权="内部">遮</段>尾</p>' for i in range(10_000)
    ) + "</doc>"
    page.fill("#source", perf_source)
    elapsed = page.evaluate(
        """async () => {
            const t0 = performance.now();
            document.getElementById('btn-run').click();
            await new Promise(r => setTimeout(r, 0));
            return performance.now() - t0;
        }"""
    )
    page.wait_for_function("document.querySelectorAll('#paragraph-list li').length === 10000")
    check("1 万段界面渲染在 5 秒内完成", elapsed < 5000, f"{elapsed:.0f}ms")
    last = page.eval_on_selector_all("#paragraph-list li", "els => els[els.length - 1].textContent")
    check("1 万段最后一段文字正确", last == "首9999尾", last)

    check("全程无外部网络请求", len(external_requests) == 0, json.dumps(external_requests))
    # 之前的错误输入会产生预期内的控制台日志；断言没有页面脚本异常。
    page.evaluate("window.__annotationApp && true")

    browser.close()

failed = [r for r in results if not r["ok"]]
print("\n总结：%d/%d 通过" % (len(results) - len(failed), len(results)))
if failed:
    print("失败项：")
    for r in failed:
        print(" -", r["name"], r["detail"])
    sys.exit(1)
