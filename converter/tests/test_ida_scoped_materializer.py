from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "converter"))
import ida_scoped_materializer as materializer


class IdaScopedMaterializerTests(unittest.TestCase):
    def test_excluded_multiline_call_is_replaced_and_hashed(self):
        source = "int f(void) {\n  result = logger(\n    \"x)\", 1);\n  return result;\n}\n"
        result, record = materializer.replace_call_assignment(source, "logger")
        self.assertIn("result = 0;", result)
        self.assertNotIn("logger(", result)
        self.assertEqual(record["callee"], "logger")

    def test_xsp_locals_share_the_ida_frame_without_guessing_new_size(self):
        source = (
            "void f(void) {\n"
            "  char a[12]; // [xsp+60h] [xbp+40h] BYREF\n"
            "  int b; // [xsp+6Ch] [xbp+4Ch] BYREF\n"
            "  memcpy(&b, a, 4);\n"
            "}\n"
        )
        result, records = materializer.materialize_binary_frame(source, 608)
        self.assertIn("char __ida_stack_frame[608];", result)
        self.assertIn("char *a = __ida_stack_frame + 96;", result)
        self.assertIn("char *b = __ida_stack_frame + 108;", result)
        self.assertIn("memcpy(b, a, 4);", result)
        self.assertEqual([item["xsp_offset"] for item in records], [96, 108])

    def test_scalar_value_use_is_rejected(self):
        source = (
            "void f(void) {\n"
            "  int b; // [xsp+6Ch] [xbp+4Ch] BYREF\n"
            "  b = 7;\n"
            "}\n"
        )
        with self.assertRaisesRegex(ValueError, "uses other than address-taking"):
            materializer.materialize_binary_frame(source, 608)


if __name__ == "__main__":
    unittest.main()
