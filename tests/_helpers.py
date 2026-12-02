"""测试公用构造器。"""

from __future__ import annotations

import copy


def base_input() -> dict:
    """返回一个内容确定、可发布的合成输入，各测试在此基础上改动。"""
    return copy.deepcopy(
        {
            "components": [
                {
                    "component": "app",
                    "version": "1.0",
                    "terms": [
                        {
                            "term_id": "eula",
                            "obligations": ["notice_copyright"],
                        },
                        {
                            "term_id": "oss",
                            "obligations": ["notice_copyright", "copyleft"],
                        },
                    ],
                },
                {
                    "component": "libcrypto",
                    "version": "2.1",
                    "terms": [
                        {
                            "term_id": "apache",
                            "obligations": [
                                "notice_copyright",
                                "patent_grant",
                            ],
                        },
                        {
                            "term_id": "gpl",
                            "obligations": ["copyleft", "notice_copyright"],
                        },
                    ],
                },
                {
                    "component": "util",
                    "version": "0.9",
                    "terms": [
                        {"term_id": "mit", "obligations": ["notice_copyright"]},
                    ],
                },
            ],
            "packages": [
                {
                    "package_id": "pkg-server",
                    "files": [
                        {
                            "path": "bin/app",
                            "component": "app",
                            "version": "1.0",
                        },
                        {
                            "path": "lib/libcrypto.a",
                            "component": "libcrypto",
                            "version": "2.1",
                        },
                        {
                            "path": "lib/util.so",
                            "component": "util",
                            "version": "0.9",
                        },
                    ],
                },
                {
                    "package_id": "pkg-desktop",
                    "files": [
                        {
                            "path": "app.exe",
                            "component": "app",
                            "version": "1.0",
                        },
                        {
                            "path": "util.dll",
                            "component": "util",
                            "version": "0.9",
                        },
                    ],
                },
            ],
            "relationships": [
                {
                    "relation": "static_inclusion",
                    "upper": {"component": "app", "version": "1.0"},
                    "lower": {"component": "libcrypto", "version": "2.1"},
                },
                {
                    "relation": "dynamic_linking",
                    "upper": {"component": "app", "version": "1.0"},
                    "lower": {"component": "util", "version": "0.9"},
                },
                {
                    "relation": "separate_process",
                    "upper": {"component": "app", "version": "1.0"},
                    "lower": {"component": "util", "version": "0.9"},
                },
            ],
            "rule_table": {
                "static_inclusion": [
                    "copyleft",
                    "notice_copyright",
                    "patent_grant",
                ],
                "dynamic_linking": ["notice_copyright"],
                "separate_process": [],
            },
            "conflicting_obligations": [["copyleft", "patent_grant"]],
            "forbidden_obligations": [],
            "notices": {
                "notice_copyright": "版权声明",
                "copyleft": "copyleft 声明",
                "patent_grant": "专利授权声明",
            },
        }
    )
