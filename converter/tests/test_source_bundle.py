"""Multiple C sources share the unchanged whole-program conversion pipeline."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "converter"))

import ast_program_game
import compiler
import puzzle_core
import puzzle_dsl
import puzzle_state_game
import run as converter_run


CLANG_AVAILABLE = bool(shutil.which("clang") or compiler._unity_candidates())


ENTRY_SOURCE = """\
extern int helper(int);

int main(void) {
    return helper(8);
}
"""

HELPER_SOURCE = """\
#include "helper_constants.h"

int helper(int position) {
    char box[HELPER_SIZE];
    box[position] = 1;
    return box[0];
}
"""


class SourceBundleTests(unittest.TestCase):
    @staticmethod
    def write_fixture(root: Path) -> tuple[Path, Path]:
        source = root / "main.c"
        helper = root / "helper.c"
        source.write_text(ENTRY_SOURCE, encoding="utf-8")
        helper.write_text(HELPER_SOURCE, encoding="utf-8")
        (root / "helper_constants.h").write_text(
            "#define HELPER_SIZE 8\n", encoding="utf-8")
        return source, helper

    def test_default_single_source_snapshot_is_unchanged(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "main.c"
            private = root / "private"
            private.mkdir()
            source.write_text(ENTRY_SOURCE, encoding="utf-8")

            selected, manifest, local_include = converter_run.prepare_source(
                source, private, None)

            self.assertIsNone(manifest)
            self.assertEqual(selected.read_text(encoding="utf-8"), ENTRY_SOURCE)
            self.assertEqual(local_include, source.parent)

    @unittest.skipUnless(CLANG_AVAILABLE, "Clang is required for source conversion")
    def test_extra_definition_becomes_an_internal_reachable_call(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, helper = self.write_fixture(root)
            private = root / "private"
            private.mkdir()

            selected, manifest, local_include = converter_run.prepare_source(
                source, private, None, [helper])
            self.assertEqual(manifest["format"], "C-SOURCE-BUNDLE-1")
            self.assertEqual(
                [item["role"] for item in manifest["members"]],
                ["entry", "definition"],
            )
            self.assertEqual(
                json.loads((private / "source_bundle.json").read_text(
                    encoding="utf-8"))["combined_sha256"],
                manifest["combined_sha256"],
            )

            compiler.configure_toolchain(local_include=local_include)
            parsed = compiler.parse_ast_source(selected)
            model, _ = ast_program_game.normalize_program(
                parsed["ast"], selected.read_text(encoding="utf-8"),
                parsed["source_sha256"])
            graph = converter_run.build_source_call_graph(model)

            self.assertEqual(graph["entry_functions"], ["main"])
            self.assertEqual(graph["reachable_functions"], ["helper", "main"])
            self.assertEqual(
                graph["internal_edges"],
                [{"caller": "main", "callee": "helper"}],
            )
            main = next(item for item in graph["functions"] if item["name"] == "main")
            self.assertEqual(main["external_calls"], [])

            dsl = puzzle_dsl.from_program_model(model)
            core = puzzle_core.lower_program(dsl)
            board, _, _ = puzzle_state_game.render(
                dsl, quest_mode="all", style="disclosed-scrolls")
            self.assertEqual({item["name"] for item in dsl["functions"]},
                             {"main", "helper"})
            self.assertEqual({item["name"] for item in core["functions"]},
                             {"main", "helper"})
            self.assertIn("MOONLIGHT PROCESSION", board)
            self.assertIn("answer brought back by MOONLIGHT PROCESSION using 8", board)

    @unittest.skipUnless(CLANG_AVAILABLE, "Clang is required for source conversion")
    def test_cli_writes_bundle_and_call_graph_without_changing_presentation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, helper = self.write_fixture(root)
            output = root / "output"
            completed = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "converter" / "run.py"),
                    str(source),
                    "--extra-source", str(helper),
                    "--presentation", "disclosed-scrolls",
                    "--quest-mode", "all",
                    "--output-dir", str(output),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=90,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            summary = json.loads((output / "run_summary.json").read_text(
                encoding="utf-8"))
            graph = json.loads((output / "private" / "source_call_graph.json").read_text(
                encoding="utf-8"))
            board = (output / "public" / "complete_rulebook.txt").read_text(
                encoding="utf-8")
            surface_ledger = json.loads((
                output / "private" / "surface_abstraction_ledger.json"
            ).read_text(encoding="utf-8"))

            self.assertEqual(summary["call_graph"]["internal_edges"], 1)
            self.assertEqual(summary["call_graph"]["reachable_functions"], 2)
            self.assertEqual(
                graph["internal_edges"],
                [{"caller": "main", "callee": "helper"}],
            )
            self.assertEqual(summary["translation"]["presentation_style"],
                             "disclosed-scrolls")
            self.assertEqual(summary["translation"]["presentation_layout"],
                             "shuffled")
            self.assertEqual(
                summary["translation"]["layout_seed"],
                converter_run.DEFAULT_PUBLIC_SHUFFLE_SEED,
            )
            self.assertIn("THE SKY-GARDEN FESTIVAL", board)
            self.assertIn(" SCROLL", board)
            self.assertEqual(surface_ledger["base_dsl_core_semantics"], "unchanged")

            audit_path = root / "support_audit.json"
            audited = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "converter" / "run.py"),
                    str(source),
                    "--extra-source", str(helper),
                    "--audit-support",
                    "--audit-json", str(audit_path),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=90,
                check=False,
            )
            self.assertEqual(audited.returncode, 0, audited.stderr)
            audit = json.loads(audit_path.read_text(encoding="utf-8"))
            self.assertTrue(audit["supported"])
            self.assertEqual(len(audit["source_bundle"]["members"]), 2)
            self.assertNotIn(
                "helper",
                {item["kind"] for item in audit["issues"]
                 if item["category"] == "unsupported_external"},
            )


if __name__ == "__main__":
    unittest.main()
