#!/usr/bin/env python3
"""
http_tests.py — 本地 HTTP 服务端到端测试（仅 stdlib，仅访问 127.0.0.1）

运行：python3 -I tests/http_tests.py
（脚本会自行启动/停止 server.py，无需手动开服务）

覆盖题面全部条件，N 取 32 与 45：
  1. 合法键值对按原顺序读回；多选重复值个数正确；内部项计数为 0；
  2. 越权提交内部键时服务端防御性剔除（数据最小化第二道防线）；
  3. 幂等：同一 clientToken 重复 POST 不新增回执，编号不变；
  4. 断连：回执已保存、确认前连接断开；恢复后最多一次额外 GET 取回原编号，
     服务端只新增一份回执；
  5. 用户主动再发送相同内容（新 token）→ 第二个独立编号；
  6. 输入校验边界（坏 JSON、缺 token、非数组 entries、超长）。
"""
from __future__ import annotations

import http.client
import json
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOST = "127.0.0.1"
PORT = 8123
BASE = f"http://{HOST}:{PORT}"
SECRET = "NEVER-LEAK"
PASS, FAIL = 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✔ {name}")
    else:
        FAIL += 1
        print(f"  ✖ {name} {detail}")


# ---------- 合成负载（与 js/fixtures.js 同构，独立推导） ----------
def build_payload(n: int) -> tuple[list[dict], list[dict], list[str]]:
    """返回 (含越权内部项的提交, 期望入库的合法对, 全部秘密值)。"""
    submitted: list[dict] = []
    expected: list[dict] = []
    secrets: list[str] = []
    for i in range(n):
        g = f"g{i}"
        submitted.append({"name": f"{g}.note", "value": f"note-{i}"})
        # 越权内部项：试图让服务端保存不可外发字段
        submitted.append({"name": f"internal.{g}.score", "value": f"{SECRET}-score-{i}"})
        submitted.append({"name": f"{g}.channel", "value": "on"})
        submitted.append({"name": f"{g}.pick", "value": "beta"})
        submitted.append({"name": f"{g}.pick", "value": "beta"})  # 重复值
        submitted.append({"name": f"{g}.legend_note", "value": f"legend-ok-{i}"})
        submitted.append({"name": f"{g}.hidden_token", "value": f"{SECRET}-hidden-{i}"})

        expected.append({"name": f"{g}.note", "value": f"note-{i}"})
        expected.append({"name": f"{g}.channel", "value": "on"})
        expected.append({"name": f"{g}.pick", "value": "beta"})
        expected.append({"name": f"{g}.pick", "value": "beta"})
        expected.append({"name": f"{g}.legend_note", "value": f"legend-ok-{i}"})

        secrets += [f"{SECRET}-score-{i}", f"{SECRET}-hidden-{i}"]
    return submitted, expected, secrets


# ---------- HTTP 辅助 ----------
def post_json(path: str, obj: dict) -> dict:
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(obj).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_json(path: str) -> dict:
    with urllib.request.urlopen(BASE + path, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


def raw_post_then_drop(obj: dict) -> None:
    """模拟“服务端已读请求并保存，但在发确认前断开连接”的原始 socket 客户端。"""
    body = json.dumps(obj).encode("utf-8")
    raw = (
        f"POST /api/receipts HTTP/1.1\r\nHost: {HOST}:{PORT}\r\n"
        f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n"
    ).encode("utf-8") + body
    with socket.create_connection((HOST, PORT), timeout=5) as sock:
        sock.sendall(raw)
        # 服务端故障注入会在保存后直接关连接；读取到 EOF/重置即符合预期
        try:
            data = sock.recv(64)
            # 若收到数据也只可能是空（关闭），不应包含完整响应
            assert data == b"", f"故障注入下不应返回响应，实际收到: {data[:40]!r}"
        except (ConnectionResetError, BrokenPipeError, OSError):
            pass


def wait_for_server(timeout: float = 8.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            get_json("/api/stats")
            return
        except OSError:
            time.sleep(0.15)
    raise RuntimeError("server did not start in time")


def run_suite(n: int) -> None:
    print(f"\n=== {n} 组输入 ===")
    post_json("/api/reset", {})
    submitted, expected, secrets = build_payload(n)

    # 1) 正常提交 + 顺序/重复/内部项核验
    token = f"t_{n}_primary"
    res = post_json("/api/receipts", {"clientToken": token, "entries": submitted})
    receipt = res["receipt"]
    check("首次提交 created=true", res["created"] is True)
    check("服务端按原顺序读回每个合法键值对", receipt["entries"] == expected)
    check(f"合法键值对数 = 5*{n} = {5 * n}", receipt["entryCount"] == 5 * n)
    beta_count = sum(1 for p in receipt["entries"] if p["value"] == "beta")
    check(f"重复值 beta 个数 = 2*{n} = {2 * n}", beta_count == 2 * n)
    internal = [p for p in receipt["entries"] if p["name"].startswith("internal.")]
    check("内部项计数为 0（含越权提交也被服务端剔除）", len(internal) == 0)
    stored_text = json.dumps(receipt, ensure_ascii=False)
    check("回执中不含任何不可外发秘密值", all(s not in stored_text for s in secrets))

    # 2) 幂等：同 token 再 POST，不新增、编号不变
    before = len(get_json("/api/receipts")["receipts"])
    res2 = post_json("/api/receipts", {"clientToken": token, "entries": submitted})
    after = len(get_json("/api/receipts")["receipts"])
    check("同 token 重试 created=false", res2["created"] is False)
    check("同 token 返回同一回执编号", res2["receipt"]["receiptId"] == receipt["receiptId"])
    check("同 token 重试不新增回执份数", before == after == 1)

    # 3) 断连：已保存但确认前断开
    fault_token = f"t_{n}_fault"
    post_json("/api/fault/next", {})
    raw_post_then_drop({"clientToken": fault_token, "entries": submitted})
    # 恢复：最多一次额外 GET 取回原编号
    stats_before = get_json("/api/stats")
    recovered = get_json(f"/api/receipts/{fault_token}")["receipt"]
    stats_after = get_json("/api/stats")
    extra = stats_after["tokenRequests"].get(fault_token, 0) - stats_before["tokenRequests"].get(fault_token, 0)
    check("恢复请求取回了原回执编号（断连期间已保存）", recovered["receiptId"].startswith("R-"))
    check("恢复后回执内容与提交一致（顺序/重复值不变）", recovered["entries"] == expected)
    check("恢复只用了最多 1 次额外请求", extra == 1, f"实际额外请求 {extra}")
    receipts = get_json("/api/receipts")["receipts"]
    fault_copies = [r for r in receipts if r["clientToken"] == fault_token]
    check("服务端只新增了一份故障回执", len(fault_copies) == 1)
    check("故障回执与正常回执编号不同", recovered["receiptId"] != receipt["receiptId"])

    # 4) 用户主动再次发送完全相同内容（新 token）→ 第二个独立编号
    total_before = len(get_json("/api/receipts")["receipts"])
    resend = post_json("/api/receipts", {"clientToken": f"t_{n}_resend", "entries": submitted})
    total_after = len(get_json("/api/receipts")["receipts"])
    check("主动再发送 created=true", resend["created"] is True)
    check("主动再发送生成第二个独立编号",
          resend["receipt"]["receiptId"] not in {receipt["receiptId"], recovered["receiptId"]})
    check("主动再发送内容与首次完全一致", resend["receipt"]["entries"] == expected)
    check("总回执份数恰好 +1", total_after == total_before + 1)


def run_validation_cases() -> None:
    print("\n=== 输入校验边界 ===")
    post_json("/api/reset", {})

    def expect_400(name: str, obj: dict) -> None:
        try:
            post_json("/api/receipts", obj)
            check(name, False, "未返回 400")
        except urllib.error.HTTPError as e:
            check(name + "（400）", e.code == 400)

    expect_400("缺少 clientToken", {"entries": []})
    expect_400("clientToken 非字符串", {"clientToken": 123, "entries": []})
    expect_400("entries 非数组", {"clientToken": "t", "entries": {}})
    expect_400("条目 name 非法", {"clientToken": "t", "entries": [{"name": "", "value": "x"}]})
    expect_400("条目 value 非字符串", {"clientToken": "t", "entries": [{"name": "a", "value": 1}]})
    expect_400("条目数超上限", {"clientToken": "t",
                              "entries": [{"name": "a", "value": "x"}] * 5000})

    # 坏 JSON 原始请求
    try:
        req = urllib.request.Request(BASE + "/api/receipts", data=b"{not-json",
                                     headers={"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=5)
        check("坏 JSON 返回 400", False)
    except urllib.error.HTTPError as e:
        check("坏 JSON 返回 400", e.code == 400)

    # 不存在的 token 取回 → 404
    try:
        get_json("/api/receipts/t_does_not_exist")
        check("未知 token 取回返回 404", False)
    except urllib.error.HTTPError as e:
        check("未知 token 取回返回 404", e.code == 404)


def run_static_check() -> None:
    print("\n=== 静态资源 ===")
    with urllib.request.urlopen(BASE + "/", timeout=5) as resp:
        html = resp.read().decode("utf-8")
    check("首页可访问且含入口标题", "录入回执" in html)
    with urllib.request.urlopen(BASE + "/js/core.js", timeout=5) as resp:
        check("core.js 以 JS 类型返回", "javascript" in resp.headers.get("Content-Type", ""))
    # 路径穿越被拒绝
    try:
        get_json("/../server.py")
        check("路径穿越被拒绝", False)
    except (urllib.error.HTTPError, OSError):
        check("路径穿越被拒绝", True)


def main() -> int:
    server = subprocess.Popen(
        [sys.executable, "-I", str(ROOT / "server.py")],
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        wait_for_server()
        run_static_check()
        for n in (32, 45):
            run_suite(n)
        run_validation_cases()
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()

    print(f"\n结果：{PASS} 通过 / {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
