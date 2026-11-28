"""测试四：字典装载器与边界情况（空清单、深链、最小能力语义）。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import unittest

from capaudit import Reconciler, load_package
from capaudit.models import ArchitectureSpec, Package, ServiceSpec

from fixtures import build_loaded_package, build_package


class LoaderTest(unittest.TestCase):
    def test_loader_roundtrip_matches_dataclass_package(self) -> None:
        loaded = build_loaded_package()
        direct = build_package()
        self.assertEqual(set(loaded.architectures), set(direct.architectures))

        loaded_aa64 = loaded.architectures["aa64"]
        direct_aa64 = direct.architectures["aa64"]
        self.assertEqual(loaded_aa64.capability_map, direct_aa64.capability_map)
        self.assertEqual(set(loaded_aa64.services), set(direct_aa64.services))
        for name, svc in direct_aa64.services.items():
            self.assertEqual(loaded_aa64.services[name], svc)

    def test_loader_accepts_string_number_keys(self) -> None:
        pkg = build_loaded_package()
        self.assertEqual(pkg.architectures["aa64"].capability_map[12], "net_raw")

    def test_loader_mode_grants_normalized(self) -> None:
        svc = build_loaded_package().architectures["aa64"].services["initd"]
        self.assertEqual(svc.mode_grants, (("boot", (20,)),))

    def test_loader_empty_package(self) -> None:
        report = Reconciler(
            load_package({"architectures": {}})
        ).audit("aa64", "boot")
        self.assertEqual(report.services, {})
        self.assertEqual(len(report.pending), 1)

    def test_loader_architecture_without_services(self) -> None:
        pkg = load_package(
            {"architectures": {"x": {"capability_map": {"1": "only_one"}}}}
        )
        report = Reconciler(pkg).audit("x", "boot")
        self.assertEqual(report.architecture, "x")
        self.assertEqual(report.services, {})
        self.assertEqual(report.pending, ())

    def test_loader_rejects_non_mapping_capability_key(self) -> None:
        with self.assertRaises(TypeError):
            load_package(
                {"architectures": {"x": {"capability_map": {"oops": "c"}}}}
            )


class BoundaryTest(unittest.TestCase):
    def test_service_with_no_grants_has_empty_effective(self) -> None:
        pkg = Package(
            architectures={
                "x": ArchitectureSpec(
                    name="x",
                    capability_map={1: "a"},
                    services={"empty": ServiceSpec(name="empty")},
                )
            }
        )
        report = Reconciler(pkg).audit("x", "any")
        self.assertEqual(report.services["empty"].effective, {})
        self.assertEqual(report.services["empty"].excess, ())

    def test_minimum_computed_by_semantic_not_number(self) -> None:
        # minimum 中的编号经映射得到语义集合，与有效能力按语义比较
        report = Reconciler(build_package()).audit("aa64", "normal")
        logd = report.services["logd"]
        self.assertEqual(logd.minimum_semantics, frozenset({"sys_time", "net_raw"}))

    def test_deep_inheritance_chain_preserves_full_origins(self) -> None:
        # collector -> bootonly -> initd：三层链溯源完整
        boot = Reconciler(build_package()).audit("aa64", "boot")
        state = boot.services["collector"].effective["net_raw"]
        self.assertEqual(
            [o.service for o in state.origins],
            ["initd", "bootonly", "collector"],
        )

    def test_self_parent_is_reported_as_cycle(self) -> None:
        pkg = Package(
            architectures={
                "x": ArchitectureSpec(
                    name="x",
                    capability_map={1: "a"},
                    services={"loop": ServiceSpec(name="loop", parent="loop")},
                )
            }
        )
        report = Reconciler(pkg).audit("x", "m")
        self.assertNotIn("loop", report.services)
        self.assertEqual(report.pending[0].kind.value, "parent_cycle")

    def test_forest_siblings_inherit_independently(self) -> None:
        # 单父森林：两个子服务各自继承同一父服务，互不干扰
        pkg = Package(
            architectures={
                "x": ArchitectureSpec(
                    name="x",
                    capability_map={1: "a", 2: "b"},
                    services={
                        "root": ServiceSpec(name="root", grants=(1,), minimum=(1,)),
                        "c1": ServiceSpec(name="c1", parent="root", minimum=(1,)),
                        "c2": ServiceSpec(name="c2", parent="root"),
                    },
                )
            }
        )
        report = Reconciler(pkg).audit("x", "m")
        self.assertEqual(set(report.services["c1"].effective), {"a"})
        self.assertEqual(report.services["c1"].excess, ())
        c2_excess = {f.semantic for f in report.services["c2"].excess}
        self.assertEqual(c2_excess, {"a"})

    def test_clear_then_regrant_keeps_capability_with_new_origin(self) -> None:
        pkg = Package(
            architectures={
                "x": ArchitectureSpec(
                    name="x",
                    capability_map={1: "a"},
                    services={
                        "root": ServiceSpec(name="root", grants=(1,)),
                        "child": ServiceSpec(
                            name="child", parent="root", clears=(1,), grants=(1,)
                        ),
                    },
                )
            }
        )
        report = Reconciler(pkg).audit("x", "m")
        child = report.services["child"]
        self.assertIn("a", child.effective)
        # 清除记为一次实际撤去，随后直接授权重新建立、溯源从 child 开始
        self.assertEqual(len(child.removals), 1)
        self.assertEqual(child.effective["a"].origins[0].service, "child")

    def test_audit_is_deterministic_across_calls(self) -> None:
        reconciler = Reconciler(build_package())
        first = reconciler.audit("aa64", "normal")
        second = reconciler.audit("aa64", "normal")
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
