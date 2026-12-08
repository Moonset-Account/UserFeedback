#!/usr/bin/env python3
"""确定性构建：生成两个站点共享的旧版脚本（合成数据）、公开目录与内部定位资料。

所有内容均为本机合成，不联网、不读取任何外部资源。
运行方式：python3 -I build/build.py
输出目录：generated/
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
from collections import OrderedDict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "generated")
WEBROOT = os.path.join(OUT, "webroot")
INTERNAL = os.path.join(OUT, "internal")
MANIFESTS = os.path.join(OUT, "manifests")
REPORTS = os.path.join(OUT, "reports")
ASSETS = os.path.join(ROOT, "assets")

SITES = OrderedDict([
    ("site-alpha", {
        "display_name": "站点 Alpha（发布版仍保留内部调试资格）",
        "eligibility": "internal-debug-retained",
        "reason": "该站点发布流程仍登记内部调试资格，允许内部解析服务还原原始位置。",
    }),
    ("site-bravo", {
        "display_name": "站点 Bravo（内部调试资格已撤回）",
        "eligibility": "withdrawn",
        "reason": "内部调试资格已撤回，内部解析服务对其一律查无结果；资源内容相同也不继承资格。",
    }),
])
VERSIONS = ("1.4.2", "1.4.3")
ALPHA_SITE = "site-alpha"
BRAVO_SITE = "site-bravo"
BUNDLE_NAME = "shared-legacy.min.js"
MAP_NAME = BUNDLE_NAME + ".map"

# ---------------------------------------------------------------------------
# 合成原始源码（仅存在于内部目录，从不进入公开目录）
# ---------------------------------------------------------------------------
SOURCES = OrderedDict([
    ("src/math.js", """\
// 合成旧版模块 math（本机生成，无外部代码）。
function legacyAdd(a, b) {
  if (typeof a !== 'number' || typeof b !== 'number') {
    throw new TypeError('legacyAdd: numeric operands are required');
  }
  return a + b;
}
"""),
    ("src/greet.js", """\
// 合成旧版模块 greet（本机生成，无外部代码）。
function legacyGreet(name) {
  if (typeof name !== 'string' || name.length === 0) {
    throw new Error('legacyGreet: non-empty string name is required');
  }
  return 'hello ' + name;
}
"""),
    ("src/main.js", """\
// 合成旧版模块 main（本机生成，无外部代码）。
function legacyRun(inputs) {
  if (!Array.isArray(inputs)) {
    throw new TypeError('legacyRun: inputs must be an array');
  }
  var total = legacyAdd(inputs[0], inputs[1]);
  return legacyGreet('item') + ':' + total;
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = {
    legacyAdd: legacyAdd,
    legacyGreet: legacyGreet,
    legacyRun: legacyRun
  };
}
if (typeof window !== 'undefined') {
  window.SharedLegacy = {
    legacyAdd: legacyAdd,
    legacyGreet: legacyGreet,
    legacyRun: legacyRun
  };
}
"""),
])

# ---------------------------------------------------------------------------
# 确定性压缩产物（手工固定的三行单行模块，公开目录不附带 sourceMappingURL）
# ---------------------------------------------------------------------------
BUNDLE_LINES = [
    "function legacyAdd(a,b){if(typeof a!=='number'||typeof b!=='number'){"
    "throw new TypeError('legacyAdd: numeric operands are required');}return a+b;}",
    "function legacyGreet(name){if(typeof name!=='string'||name.length===0){"
    "throw new Error('legacyGreet: non-empty string name is required');}return 'hello '+name;}",
    "function legacyRun(inputs){if(!Array.isArray(inputs)){"
    "throw new TypeError('legacyRun: inputs must be an array');}"
    "var total=legacyAdd(inputs[0],inputs[1]);return legacyGreet('item')+':'+total;}"
    "if(typeof module!=='undefined'&&module.exports){"
    "module.exports={legacyAdd:legacyAdd,legacyGreet:legacyGreet,legacyRun:legacyRun};}"
    "if(typeof window!=='undefined'){"
    "window.SharedLegacy={legacyAdd:legacyAdd,legacyGreet:legacyGreet,legacyRun:legacyRun};}",
]

VLQ_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
VLQ_MASK = 0x1F
VLQ_CONT = 0x20


def vlq_encode(value: int) -> str:
    """有符号整数 -> Base64 VLQ 字符串（每 5 位一组，非末组置延续位）。"""
    if value < 0:
        num = ((-value) << 1) - 1
    else:
        num = value << 1
    out = ""
    while True:
        digit = num & VLQ_MASK
        num >>= 5
        if num > 0:
            digit |= VLQ_CONT
        out += VLQ_CHARS[digit]
        if num == 0:
            return out


def encode_mappings(lines_segments: list[list[tuple]]) -> str:
    """segments: 每行若干 (gen_col0, src_idx, orig_line0, orig_col0)，按生成列升序。"""
    encoded_lines = []
    prev_src = 0
    prev_orig_line = 0
    prev_orig_col = 0
    for line_index, segments in enumerate(lines_segments):
        prev_gen_col = 0
        encoded = []
        for gen_col, src_idx, orig_line, orig_col in segments:
            fields = [gen_col - prev_gen_col,
                      src_idx - prev_src,
                      orig_line - prev_orig_line,
                      orig_col - prev_orig_col]
            encoded.append("".join(vlq_encode(v) for v in fields))
            prev_gen_col = gen_col
            prev_src = src_idx
            prev_orig_line = orig_line
            prev_orig_col = orig_col
        encoded_lines.append(",".join(encoded))
    return ";".join(encoded_lines)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_file(path: str, content: str | bytes) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if isinstance(content, str):
        content = content.encode("utf-8")
    with open(path, "wb") as fh:
        fh.write(content)


def find_line_col(text: str, needle: str, zero_line: int) -> tuple[int, int]:
    """返回 needle 在指定 0 基行中的 0 基列。"""
    col = BUNDLE_LINES[zero_line].index(needle)
    return zero_line, col


def source_line_index(source: str, prefix: str) -> int:
    for idx, line in enumerate(source.splitlines()):
        if line.startswith(prefix):
            return idx
    raise RuntimeError("源码标记未找到: " + prefix)


def build() -> None:
    if os.path.exists(OUT):
        shutil.rmtree(OUT)
    for d in (WEBROOT, INTERNAL, MANIFESTS, REPORTS):
        os.makedirs(d, exist_ok=True)

    bundle_text = "\n".join(BUNDLE_LINES) + "\n"
    bundle_bytes = bundle_text.encode("utf-8")

    # ---- 标记位置（构建期真实计算，供映射、元数据与核验共用）----------------
    math_throw_line0 = source_line_index(SOURCES["src/math.js"], "    throw")
    greet_throw_line0 = source_line_index(SOURCES["src/greet.js"], "    throw")
    main_throw_line0 = source_line_index(SOURCES["src/main.js"], "    throw")
    main_add_line0 = source_line_index(SOURCES["src/main.js"], "  var total")
    main_greet_line0 = source_line_index(SOURCES["src/main.js"], "  return legacyGreet")

    t_math = find_line_col(BUNDLE_LINES[0], "throw new TypeError", 0)
    t_greet = find_line_col(BUNDLE_LINES[1], "throw new Error", 1)
    t_main = find_line_col(BUNDLE_LINES[2], "throw new TypeError", 2)
    call_add = find_line_col(BUNDLE_LINES[2], "legacyAdd(inputs", 2)
    call_greet = find_line_col(BUNDLE_LINES[2], "legacyGreet('item')", 2)

    # 每行映射段（0 基坐标）
    segments_per_line = [
        [
            (0, 0, 0, 0),
            (t_math[1], 0, math_throw_line0, 4),
            (BUNDLE_LINES[0].index("return a+b"), 0,
             source_line_index(SOURCES["src/math.js"], "  return"), 2),
        ],
        [
            (0, 1, 0, 0),
            (t_greet[1], 1, greet_throw_line0, 4),
            (BUNDLE_LINES[1].index("return 'hello'"), 1,
             source_line_index(SOURCES["src/greet.js"], "  return"), 2),
        ],
        [
            (0, 2, 0, 0),
            (t_main[1], 2, main_throw_line0, 4),
            (call_add[1], 2, main_add_line0,
             SOURCES["src/main.js"].splitlines()[main_add_line0].index("legacyAdd")),
            (call_greet[1], 2, main_greet_line0,
             SOURCES["src/main.js"].splitlines()[main_greet_line0].index("legacyGreet")),
        ],
    ]
    mappings = encode_mappings(segments_per_line)
    source_map = OrderedDict([
        ("version", 3),
        ("file", BUNDLE_NAME),
        ("sources", list(SOURCES.keys())),
        ("sourcesContent", list(SOURCES.values())),
        ("names", []),
        ("mappings", mappings),
    ])
    map_text = json.dumps(source_map, ensure_ascii=False, indent=2)
    map_bytes = map_text.encode("utf-8")

    # ---- 公开目录：只放脚本本体，绝不放映射/源码 ----------------------------
    public_entries = []
    for site in SITES:
        for version in VERSIONS:
            rel = f"sites/{site}/{version}/{BUNDLE_NAME}"
            write_file(os.path.join(WEBROOT, rel), bundle_bytes)
            public_entries.append(rel)

    # ---- 内部目录：两个站点存放字节完全相同的映射与源码 ---------------------
    for site in SITES:
        for version in VERSIONS:
            base = os.path.join(INTERNAL, site, version)
            write_file(os.path.join(base, MAP_NAME), map_bytes)
            write_file(os.path.join(base, BUNDLE_NAME), bundle_bytes)
            for src_path, src_text in SOURCES.items():
                write_file(os.path.join(base, src_path), src_text)

    # ---- 仪表盘静态资源 -----------------------------------------------------
    for name in ("index.html", "dashboard.js", "dashboard.css"):
        shutil.copy2(os.path.join(ASSETS, name), os.path.join(WEBROOT, name))

    # ---- 公开清单（哈希/字节数，供逐项核对） --------------------------------
    public_manifest = OrderedDict([
        ("bundle_name", BUNDLE_NAME),
        ("bundle_sha256", sha256_bytes(bundle_bytes)),
        ("bundle_bytes", len(bundle_bytes)),
        ("entries", []),
    ])
    for rel in public_entries:
        public_manifest["entries"].append(OrderedDict([
            ("path", "/" + rel),
            ("sha256", sha256_bytes(bundle_bytes)),
            ("bytes", len(bundle_bytes)),
            ("content_type", "application/javascript; charset=utf-8"),
        ]))
    write_file(os.path.join(MANIFESTS, "public_manifest.json"),
               json.dumps(public_manifest, ensure_ascii=False, indent=2))

    # ---- 私有定位文件探测清单（公开入口必须全部非 2xx） ---------------------
    private_names = [
        MAP_NAME,
        "shared-legacy.js",
        "shared-legacy.min.js.unminified.js",
        "shared-legacy.min.js.map.bak",
        "shared-legacy.MIN.JS.MAP",
        "legacy-debug.map",
        "internal-location.json",
        "src/",
        "sources/",
        "internal/",
        "debug/",
    ]
    probes = []
    for site in SITES:
        for version in VERSIONS:
            for name in private_names:
                probes.append(OrderedDict([
                    ("path", f"/sites/{site}/{version}/{name}"),
                    ("reason", "内部定位资料/目录列举不得通过公开静态入口取得"),
                ]))
    # 内部目录树即便路径猜中也必须不可达
    for site in SITES:
        for version in VERSIONS:
            probes.append(OrderedDict([
                ("path", f"/internal/{site}/{version}/{MAP_NAME}"),
                ("reason", "内部目录不得位于公开根之下"),
            ]))
    # 归一化/编码穿越的边界探测（防御性核对，不包含任何绕过利用）
    traversal = [
        f"/%2e%2e/internal/{ALPHA_SITE}/{VERSIONS[0]}/{MAP_NAME}",
        f"/sites/{ALPHA_SITE}/../../internal/{ALPHA_SITE}/{VERSIONS[0]}/{MAP_NAME}",
        "/sites/..%2f..%2finternal/registry.json",
    ]
    probe_manifest = OrderedDict([
        ("private_probes", probes),
        ("traversal_probes", [OrderedDict([("path", p),
                                           ("reason", "路径归一化后越界必须拒绝")])
                              for p in traversal]),
    ])
    write_file(os.path.join(MANIFESTS, "private_probe_manifest.json"),
               json.dumps(probe_manifest, ensure_ascii=False, indent=2))

    # ---- 资格登记：以（站点, 版本）为键，与资源内容完全无关 -----------------
    registry = OrderedDict([
        ("note", "资格按站点发布登记判定；资源字节相同不构成资格继承。"),
        ("sites", OrderedDict()),
    ])
    for site, meta in SITES.items():
        registry["sites"][site] = OrderedDict([
            ("display_name", meta["display_name"]),
            ("versions", OrderedDict([
                (version, OrderedDict([
                    ("eligibility", meta["eligibility"]),
                    ("reason", meta["reason"]),
                ])) for version in VERSIONS
            ])),
        ])
    write_file(os.path.join(MANIFESTS, "eligibility_registry.json"),
               json.dumps(registry, ensure_ascii=False, indent=2))

    # ---- 构建元数据：错误标记与期望的原始位置（1 基，便于人读） -------------
    def one_based(line0: int, col0: int) -> dict:
        return {"line": line0 + 1, "column": col0 + 1}

    build_meta = OrderedDict([
        ("bundle_name", BUNDLE_NAME),
        ("bundle_sha256", sha256_bytes(bundle_bytes)),
        ("map_sha256", sha256_bytes(map_bytes)),
        ("throw_markers", [
            OrderedDict([
                ("name", "legacyAdd 非数字参数 TypeError"),
                ("generated", one_based(*t_math)),
                ("original", OrderedDict([
                    ("source", "src/math.js"),
                    ("line", math_throw_line0 + 1),
                    ("column", 5),
                ])),
                ("runtime_trigger", "legacyAdd('x', 1)"),
            ]),
            OrderedDict([
                ("name", "legacyGreet 空字符串 Error"),
                ("generated", one_based(*t_greet)),
                ("original", OrderedDict([
                    ("source", "src/greet.js"),
                    ("line", greet_throw_line0 + 1),
                    ("column", 5),
                ])),
                ("runtime_trigger", "legacyGreet('')"),
            ]),
            OrderedDict([
                ("name", "legacyRun 非数组 TypeError"),
                ("generated", one_based(*t_main)),
                ("original", OrderedDict([
                    ("source", "src/main.js"),
                    ("line", main_throw_line0 + 1),
                    ("column", 5),
                ])),
                ("runtime_trigger", "legacyRun(null)"),
            ]),
        ]),
        ("call_markers", [
            OrderedDict([
                ("name", "main 内 legacyAdd 调用"),
                ("generated", one_based(*call_add)),
                ("original", OrderedDict([
                    ("source", "src/main.js"),
                    ("line", main_add_line0 + 1),
                    ("column", SOURCES["src/main.js"].splitlines()[main_add_line0]
                     .index("legacyAdd") + 1),
                ])),
            ]),
            OrderedDict([
                ("name", "main 内 legacyGreet 调用"),
                ("generated", one_based(*call_greet)),
                ("original", OrderedDict([
                    ("source", "src/main.js"),
                    ("line", main_greet_line0 + 1),
                    ("column", SOURCES["src/main.js"].splitlines()[main_greet_line0]
                     .index("legacyGreet") + 1),
                ])),
            ]),
        ]),
    ])
    write_file(os.path.join(MANIFESTS, "build_meta.json"),
               json.dumps(build_meta, ensure_ascii=False, indent=2))

    # ---- 仪表盘只读数据副本（不含源码/映射内容，仅清单与标记） -------------
    web_data = os.path.join(WEBROOT, "data")
    for name in ("public_manifest.json", "private_probe_manifest.json",
                 "eligibility_registry.json", "build_meta.json"):
        shutil.copy2(os.path.join(MANIFESTS, name), os.path.join(web_data, name))

    print("构建完成：")
    print(f"  公开根目录 : {WEBROOT}")
    print(f"  内部目录   : {INTERNAL}")
    print(f"  清单目录   : {MANIFESTS}")
    print(f"  脚本 sha256: {sha256_bytes(bundle_bytes)}")
    print(f"  映射 sha256: {sha256_bytes(map_bytes)}（仅内部目录，两站点字节相同）")


def main() -> None:
    parser = argparse.ArgumentParser(description="本机合成构建，不联网。")
    parser.parse_args()
    build()


if __name__ == "__main__":
    main()
