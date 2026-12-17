"""End-to-end checks against a checked-in source fixture."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
CONVERTER = ROOT / "converter"
sys.path.insert(0, str(CONVERTER))

import compiler
import puzzle_core_runtime
import puzzle_dsl


def clang_arguments() -> list[str] | None:
    executable = shutil.which("clang") or shutil.which("clang.exe")
    if executable:
        return ["--clang", executable]
    candidates = compiler._unity_candidates()
    if candidates:
        clang, include = candidates[0]
        return ["--clang", str(clang), "--include-dir", str(include)]
    return None


CLANG_ARGUMENTS = clang_arguments()


@unittest.skipUnless(CLANG_ARGUMENTS, "Clang is required for source conversion")
class PublicPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        cls.source = (
            ROOT / "benchmarks" / "synthetic" / "pointer-arithmetic"
            / "stack_byte_pointer_oob.c"
        )
        cls.first = cls.root / "first"
        cls.second = cls.root / "second"
        for output in (cls.first, cls.second):
            command = [
                sys.executable,
                str(CONVERTER / "run.py"),
                str(cls.source),
                "--presentation", "disclosed-scrolls",
                "--quest-mode", "all",
                "--no-shuffle",
                "--output-dir", str(output),
                *CLANG_ARGUMENTS,
            ]
            completed = subprocess.run(
                command,
                cwd=ROOT,
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                check=False,
            )
            if completed.returncode != 0:
                raise AssertionError(
                    f"converter failed ({completed.returncode})\n"
                    f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
                )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temporary.cleanup()

    @staticmethod
    def load(path: Path) -> dict:
        return json.loads(path.read_text(encoding="utf-8"))

    def test_public_rendering_is_deterministic_and_has_no_banner(self):
        first = (self.first / "public" / "complete_rulebook.txt").read_text(
            encoding="utf-8"
        )
        second = (self.second / "public" / "complete_rulebook.txt").read_text(
            encoding="utf-8"
        )
        self.assertEqual(first, second)
        self.assertNotIn("RESEARCH NOTE", first)
        self.assertNotIn("RESEARCH DISCLOSURE", first)
        summary = self.load(self.first / "run_summary.json")
        self.assertNotIn("research_disclosure_visible", summary["translation"])
        self.assertNotIn("AI_used_during_generation", summary)

    def test_dsl_and_core_agree_on_boundary_inputs(self):
        dsl = self.load(self.first / "private" / "program_dsl.json")
        core = self.load(self.first / "private" / "program_core.json")
        for value, expected in ((7, "returned"), (8, "broken")):
            with self.subTest(value=value):
                dsl_result = puzzle_dsl.execute(dsl, value)
                core_result = puzzle_core_runtime.execute(core, value)
                self.assertEqual(dsl_result["status"], expected)
                self.assertEqual(core_result["status"], expected)
                self.assertEqual(
                    (dsl_result["status"], dsl_result["error_kind"],
                     dsl_result["first_broken_move"]),
                    (core_result["status"], core_result["error_kind"],
                     core_result["first_broken_move"]),
                )

    def test_provenance_and_core_artifacts_are_emitted(self):
        required = (
            "private/program_dsl.json",
            "private/program_core.json",
            "private/core_ledger.json",
            "private/state_transition_ledger.json",
            "private/source_ast.json",
            "run_summary.json",
        )
        for relative in required:
            with self.subTest(relative=relative):
                self.assertTrue((self.first / relative).is_file())


if __name__ == "__main__":
    unittest.main()
