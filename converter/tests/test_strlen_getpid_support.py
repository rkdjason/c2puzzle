"""Contracts for strlen byte observation and deterministic getpid."""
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


SAFE_SOURCE = """\
extern int scanf(const char *, ...);
extern unsigned long strlen(const char *);
extern unsigned int getpid(void);

int main(void) {
    char buffer[4];
    unsigned int first;
    unsigned int second;
    unsigned long length;
    if (scanf("%3s", buffer) != 1) return 0;
    first = getpid();
    second = getpid();
    length = strlen(buffer);
    if (first != second || first == 0) return 0;
    return length;
}
"""

UNTERMINATED_SOURCE = """\
extern unsigned long strlen(const char *);

int main(void) {
    char buffer[4];
    buffer[0] = 65;
    buffer[1] = 66;
    buffer[2] = 67;
    buffer[3] = 68;
    return strlen(buffer);
}
"""


@unittest.skipUnless(CLANG_AVAILABLE, "Clang is required for source conversion")
class StrlenGetpidSupportTests(unittest.TestCase):
    @staticmethod
    def translate(text: str) -> tuple[dict, dict, dict]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "input.c"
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

    def test_strlen_and_getpid_are_supported_and_deterministic(self):
        dsl, core, audit = self.translate(SAFE_SOURCE)
        self.assertTrue(audit["supported"])
        self.assertEqual(puzzle_dsl.execute(dsl, "ABC")["return_value"], 3)
        self.assertEqual(puzzle_core_runtime.execute(core, "ABC")["return_value"], 3)
        external_targets = {
            operation["target"]
            for function in core["functions"]
            for block in function["blocks"]
            for operation in block["operations"]
            if operation["op"] == "call" and operation["linkage"] == "external"
        }
        self.assertTrue({"strlen", "getpid"}.issubset(external_targets))
        board, _, _ = puzzle_state_game.render(
            dsl, quest_mode="all", style="disclosed-scrolls")
        self.assertIn("stable festival identity value 1", board)
        self.assertIn("number of decorated panels before the first seal panel", board)
        self.assertIn("counted one site at a time", board)

    def test_unterminated_strlen_becomes_oob_at_the_call(self):
        dsl, core, audit = self.translate(UNTERMINATED_SOURCE)
        self.assertTrue(audit["supported"])
        dsl_result = puzzle_dsl.execute(dsl, 0)
        core_result = puzzle_core_runtime.execute(core, 0)
        self.assertEqual((dsl_result["status"], dsl_result["error_kind"]),
                         ("broken", "OOB"))
        self.assertEqual((core_result["status"], core_result["error_kind"]),
                         ("broken", "OOB"))
        self.assertEqual(dsl_result["first_broken_move"],
                         core_result["first_broken_move"])


if __name__ == "__main__":
    unittest.main()
