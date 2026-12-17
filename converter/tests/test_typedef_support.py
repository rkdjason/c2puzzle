"""Source integer typedefs reuse the existing canonical integer rules."""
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
import support_audit


CLANG_AVAILABLE = bool(shutil.which("clang") or compiler._unity_candidates())


SOURCE = """\
typedef long signed_word_t;
typedef signed_word_t ssize_t;

extern int scanf(const char *, ...);
extern ssize_t write(int, const void *, unsigned long);

static ssize_t relay(int descriptor, const char *data, unsigned long size) {
    ssize_t result;
    result = write(descriptor, data, size);
    return result;
}

int main(void) {
    char buffer[4];
    if (scanf("%3s", buffer) != 1) return 0;
    return relay(1, buffer, sizeof(ssize_t));
}
"""


@unittest.skipUnless(CLANG_AVAILABLE, "Clang is required for source conversion")
class TypedefSupportTests(unittest.TestCase):
    def test_nested_ssize_t_alias_uses_existing_long_semantics(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "input.c"
            source.write_text(SOURCE, encoding="utf-8")
            compiler.configure_toolchain(local_include=root)
            parsed = compiler.parse_ast_source(source)
            model, _ = ast_program_game.normalize_program(
                parsed["ast"], SOURCE, parsed["source_sha256"])
            audit = support_audit.audit_program(
                parsed["ast"], SOURCE, parsed["source_sha256"], parsed["inventory"])

            relay = next(function for function in model["functions"]
                         if function["name"] == "relay")
            result = next(statement for statement in relay["body"]
                          if statement["kind"] == "declare"
                          and statement["name"] == "result")
            self.assertEqual(relay["return_type"], "long")
            self.assertEqual(result["type"], "long")
            self.assertEqual(model["typedefs"]["ssize_t"], "signed_word_t")
            self.assertTrue(audit["supported"])

            dsl = puzzle_dsl.from_program_model(model)
            core = puzzle_core.lower_program(dsl)
            dsl_result = puzzle_dsl.execute(dsl, "ABC")
            core_result = puzzle_core_runtime.execute(core, "ABC")
            self.assertEqual((dsl_result["status"], dsl_result["error_kind"]),
                             ("broken", "OOB"))
            self.assertEqual((core_result["status"], core_result["error_kind"]),
                             ("broken", "OOB"))
            self.assertEqual(dsl_result["first_broken_move"],
                             core_result["first_broken_move"])


if __name__ == "__main__":
    unittest.main()
