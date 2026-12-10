"""解析 headless Chrome --dump-dom 产出的测试页结果。

用法：python3 -I parse_results.py <test-dom.html>
退出码：全部通过（允许跳过）为 0，存在失败为 1，结构缺失为 2。
仅使用标准库，且以 -I 隔离模式运行，不读取任何外部输入文件以外的东西。
"""
import html.parser
import json
import sys


class ResultParser(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_machine = False
        self.machine_depth = 0
        self.machine_text = []
        self.summary_text = []
        self.in_summary = False
        self.rows = []
        self._row = None
        self._cell = None
        self._cell_text = []
        self.in_tbody = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "pre" and attrs.get("id") == "machine-results":
            self.in_machine = True
            self.machine_depth = 1
            return
        if self.in_machine:
            self.machine_depth += 1
            return
        if tag == "div" and attrs.get("id") == "summary":
            self.in_summary = True
            return
        if tag == "tbody":
            self.in_tbody = True
        if self.in_tbody and tag == "tr":
            self._row = {"class": attrs.get("class", ""), "cells": []}
        if self._row is not None and tag == "td":
            self._cell = True
            self._cell_text = []

    def handle_endtag(self, tag):
        if self.in_machine:
            self.machine_depth -= 1
            if self.machine_depth == 0:
                self.in_machine = False
            return
        if tag == "div" and self.in_summary:
            self.in_summary = False
        if self._cell and tag == "td":
            self._row["cells"].append("".join(self._cell_text).strip())
            self._cell = False
        if self.in_tbody and tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None
        if tag == "tbody":
            self.in_tbody = False

    def handle_data(self, data):
        if self.in_machine:
            self.machine_text.append(data)
        elif self.in_summary:
            self.summary_text.append(data)
        elif self._cell:
            self._cell_text.append(data)


def main(path):
    with open(path, "r", encoding="utf-8") as handle:
        dom = handle.read()
    parser = ResultParser()
    parser.feed(dom)

    raw = "".join(parser.machine_text).strip()
    if not raw:
        print("无法定位测试结果（#machine-results 为空），页面可能未执行。", file=sys.stderr)
        return 2
    try:
        result = json.loads(raw)
    except json.JSONDecodeError as exc:
        print("测试结果 JSON 解析失败: %s" % exc, file=sys.stderr)
        return 2

    print("== 逐条用例 ==")
    for index, row in enumerate(parser.rows, start=1):
        cells = row["cells"]
        name = cells[1] if len(cells) > 1 else "?"
        status = cells[2] if len(cells) > 2 else "?"
        marker = {"pass": "✓", "fail": "✗", "skip": "−"}.get(row["class"], "?")
        print("%s %2d. [%s] %s" % (marker, index, status, name))
        if row["class"] == "fail" and len(cells) > 3:
            print("      └─ %s" % cells[3].splitlines()[0])

    print()
    print("== 汇总 ==")
    print("总计 %(total)d：通过 %(pass)d，失败 %(fail)d，跳过 %(skip)d" % result)

    if result.get("fail", 0) > 0:
        print("\n失败明细：")
        for item in result.get("failures", []):
            print("  - %s: %s" % (item.get("name"), item.get("error")))
        return 1
    print("\n全部断言通过（跳过项不影响结论）。")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("用法: python3 -I parse_results.py <test-dom.html>", file=sys.stderr)
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
