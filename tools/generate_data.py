#!/usr/bin/env python3
"""Generate fully synthetic subtitle fixtures, offline.

Layout per scenario:
  data/<scenario>/seg{1..4}/zh.txt   (exactly 64 UTF-8 bytes)
  data/<scenario>/seg{1..4}/en.txt   (exactly 64 UTF-8 bytes)
  data/<scenario>/config.json        (unequal segment boundaries)

Each segment file holds one cue sentence. The Chinese and English cue for the
same segment are deliberately different content. Files are padded with ASCII
spaces so every served subtitle file is exactly 64 bytes.
"""
import json
import os
import sys

TARGET_BYTES = 64

SCENARIOS = {
    # Unequal segment durations: 8, 9, 12, 11 (total 40s)
    "scenario-a": {
        "boundaries": [0, 8, 17, 29, 40],
        "zh": [
            "场景A第一段：清晨列车进站，旅客在排队等候。",
            "场景A第二段：车门打开，乘客依次上车找座位。",
            "场景A第三段：列车驶出城区，窗外田野在延展。",
            "场景A第四段：广播提示将到站，旅客整理行装。",
        ],
        "en": [
            "Scenario A cue 1: the early train arrives while passengers queue",
            "Scenario A cue 2: doors open and the travellers board in order x",
            "Scenario A cue 3: train leaves; green fields stretch outside now",
            "Scenario A cue 4: announcement says next station stop is nearby.",
        ],
    },
    # Different unequal durations: 5, 9, 8, 13 (total 35s), different wording
    "scenario-b": {
        "boundaries": [0, 5, 14, 22, 35],
        "zh": [
            "场景B第一段：午后起风，渔船们陆续靠岸卸货。",
            "场景B第二段：工人清点渔箱，海鸥在空中盘旋。",
            "场景B第三段：集市开摊，顾客们询问今日价格。",
            "场景B第四段：日落钟响，港口平静，灯火渐亮。",
        ],
        "en": [
            "Scenario B cue 1: wind rises at harbour as the boats return now.",
            "Scenario B cue 2: dockers count crates while gulls circle above.",
            "Scenario B cue 3: market stalls open and buyers ask fair prices.",
            "Scenario B cue 4: bells ring at sunset, harbour quiet, lamp glow",
        ],
    },
}


def pad_to_64(text: str) -> bytes:
    # Canonical on-disk form: 63 bytes of cue text followed by one LF byte.
    # The Write tool strips trailing spaces, so padding uses a final newline.
    raw = text.encode("utf-8")
    if len(raw) > TARGET_BYTES - 1:
        raise SystemExit(
            f"cue is {len(raw)} bytes (> {TARGET_BYTES - 1}): {text!r}"
        )
    return raw + b" " * (TARGET_BYTES - 1 - len(raw)) + b"\n"


def main(out_root: str) -> None:
    for name, spec in SCENARIOS.items():
        n = len(spec["boundaries"]) - 1
        if len(spec["zh"]) != n or len(spec["en"]) != n:
            raise SystemExit(f"{name}: cue count must equal segment count")
        durations = [
            spec["boundaries"][i + 1] - spec["boundaries"][i]
            for i in range(n)
        ]
        if len(set(durations)) == 1:
            raise SystemExit(f"{name}: segments must have unequal lengths")
        base = os.path.join(out_root, "data", name)
        for i in range(n):
            seg_dir = os.path.join(base, f"seg{i + 1}")
            os.makedirs(seg_dir, exist_ok=True)
            for lang in ("zh", "en"):
                blob = pad_to_64(spec[lang][i])
                assert len(blob) == TARGET_BYTES
                with open(os.path.join(seg_dir, f"{lang}.txt"), "wb") as fh:
                    fh.write(blob)
        with open(os.path.join(base, "config.json"), "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "scenario": name,
                    "segmentCount": n,
                    "boundaries": spec["boundaries"],
                    "languages": ["zh", "en"],
                    "fileBytes": TARGET_BYTES,
                },
                fh,
                ensure_ascii=False,
                indent=2,
            )
        print(
            f"[ok] {name}: {n} segments x 2 languages, "
            f"{n * 2} files x {TARGET_BYTES} bytes = {n * 2 * TARGET_BYTES} bytes"
        )


if __name__ == "__main__":
    root = sys.argv[1] if len(sys.argv) > 1 else os.getcwd()
    main(root)
