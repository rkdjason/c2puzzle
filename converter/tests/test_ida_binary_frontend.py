import json
from pathlib import Path
import tempfile
import unittest


import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ida_binary_frontend import audit_hexrays_bundle


class IdaBinaryFrontendTests(unittest.TestCase):
    def test_raw_hexrays_gaps_are_reported_without_rewriting(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            decompiled = root / "recursive_decompile"
            decompiled.mkdir()
            source = (
                "__int64 __fastcall sub_10(_QWORD a1)\n"
                "{\n"
                "  if ( qword_20 ) goto LABEL_1;\n"
                "LABEL_1:\n"
                "  return snprintf(0, 0, \"x\");\n"
                "}\n"
            )
            (decompiled / "00000010_sub_10.c").write_text(source, encoding="utf-8")
            manifest = {
                "functions": [{
                    "address": 0x10,
                    "name": "sub_10",
                    "file": "recursive_decompile/00000010_sub_10.c",
                }],
                "internal_edges": [{
                    "caller": 0x10, "site": 0x14, "callee": 0x30,
                    "name": "sub_30",
                }],
                "external_edges": [{
                    "caller": 0x10, "site": 0x18, "callee": 0x100,
                    "name": ".snprintf",
                }],
            }
            result = audit_hexrays_bundle(manifest, root)

        categories = {issue["category"] for issue in result["issues"]}
        self.assertFalse(result["supported"])
        self.assertFalse(result["board_generated"])
        self.assertIn("ida_dialect", categories)
        self.assertIn("unsupported_control_flow", categories)
        self.assertIn("unsupported_global_state", categories)
        self.assertIn("unsupported_external", categories)
        self.assertIn("truncated_internal_call_graph", categories)

    def test_supported_minimal_bundle_passes_gate(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            decompiled = root / "recursive_decompile"
            decompiled.mkdir()
            (decompiled / "00000010_f.c").write_text(
                "int f(int x) { return x + 1; }\n", encoding="utf-8")
            manifest = {
                "functions": [{
                    "address": 0x10,
                    "name": "f",
                    "file": "recursive_decompile/00000010_f.c",
                }],
                "internal_edges": [],
                "external_edges": [],
            }
            result = audit_hexrays_bundle(manifest, root)

        self.assertTrue(result["supported"])
        self.assertEqual(result["summary"]["issues"], 0)

    def test_explicitly_excluded_internal_callee_is_auditable_not_truncated(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            decompiled = root / "recursive_decompile"
            decompiled.mkdir()
            (decompiled / "00000010_f.c").write_text(
                "int f(int x) { return x + 1; }\n", encoding="utf-8")
            manifest = {
                "functions": [{
                    "address": 0x10,
                    "name": "f",
                    "file": "recursive_decompile/00000010_f.c",
                }],
                "excluded_callees": [0x20],
                "internal_edges": [{
                    "caller": 0x10, "site": 0x14, "callee": 0x20,
                    "name": "logger", "excluded": True,
                }],
                "external_edges": [],
            }
            result = audit_hexrays_bundle(manifest, root)

        self.assertTrue(result["supported"])
        self.assertEqual(result["summary"]["issues"], 0)
        self.assertEqual(result["excluded_calls"][0]["callee"], 0x20)


if __name__ == "__main__":
    unittest.main()
