"""The supported write contract observes a byte span and returns its count."""
from __future__ import annotations

from pathlib import Path
import shutil
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "converter"))

import ast_program_game
import compiler
import puzzle_core
import puzzle_core_runtime
import puzzle_dsl
import puzzle_state_game
import support_audit


CLANG_AVAILABLE = bool(shutil.which("clang") or compiler._unity_candidates())


SOURCE = """\
extern int scanf(const char *, ...);
extern long write(int, const void *, unsigned long);

int main(void) {
    char buffer[4];
    if (scanf("%3s", buffer) != 1) return 0;
    return write(DESCRIPTOR, buffer, COUNT);
}
"""


@unittest.skipUnless(CLANG_AVAILABLE, "Clang is required for source conversion")
class WriteSupportTests(unittest.TestCase):
    @staticmethod
    def translate(count: int, descriptor: int = 1) -> tuple[dict, dict, dict]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "input.c"
            text = SOURCE.replace("COUNT", str(count)).replace(
                "DESCRIPTOR", str(descriptor))
            source.write_text(text, encoding="utf-8")
            compiler.configure_toolchain(local_include=root)
            parsed = compiler.parse_ast_source(source)
            model, _ = ast_program_game.normalize_program(
                parsed["ast"], text, parsed["source_sha256"])
            audit = support_audit.audit_program(
                parsed["ast"], text, parsed["source_sha256"], parsed["inventory"])
            dsl = puzzle_dsl.from_program_model(model)
            core = puzzle_core.lower_program(dsl)
            return dsl, core, audit

    def test_oob_write_source_span_breaks_in_dsl_and_core(self):
        dsl, core, audit = self.translate(5)
        dsl_result = puzzle_dsl.execute(dsl, "ABC")
        core_result = puzzle_core_runtime.execute(core, "ABC")

        self.assertTrue(audit["supported"])
        self.assertFalse(any(
            issue["category"] == "unsupported_external" and issue["kind"] == "write"
            for issue in audit["issues"]
        ))
        self.assertEqual((dsl_result["status"], dsl_result["error_kind"]),
                         ("broken", "OOB"))
        self.assertEqual((core_result["status"], core_result["error_kind"]),
                         ("broken", "OOB"))
        self.assertEqual(dsl_result["first_broken_move"],
                         core_result["first_broken_move"])
        call = next(
            operation
            for function in core["functions"]
            for block in function["blocks"]
            for operation in block["operations"]
            if operation["op"] == "call" and operation["target"] == "write"
        )
        self.assertEqual(call["linkage"], "external")
        board, _, _ = puzzle_state_game.render(
            dsl, quest_mode="all", style="disclosed-scrolls")
        self.assertIn("visit 5 consecutive sites", board)
        self.assertIn("then announce 5", board)

    def test_in_bounds_span_returns_count(self):
        dsl, core, _ = self.translate(4)
        self.assertEqual(puzzle_dsl.execute(dsl, "ABC")["return_value"], 4)
        self.assertEqual(puzzle_core_runtime.execute(core, "ABC")["return_value"], 4)

    def test_negative_descriptor_returns_without_observing_span(self):
        dsl, core, _ = self.translate(5, descriptor=-1)
        self.assertEqual(puzzle_dsl.execute(dsl, "ABC")["return_value"], -1)
        self.assertEqual(puzzle_core_runtime.execute(core, "ABC")["return_value"], -1)


if __name__ == "__main__":
    unittest.main()
