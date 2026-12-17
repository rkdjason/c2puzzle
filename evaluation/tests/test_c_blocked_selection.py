from __future__ import annotations

import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import c_blocked_selection as selection


FIELDS = [
    "trial", "provider", "case_id", "representation", "repetition",
    "cli_status", "model_status",
]


class CBlockedSelectionTests(unittest.TestCase):
    def write_results(self, path: Path, cases: dict[str, list[str]]) -> None:
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            sequence = 0
            for case_id, statuses in cases.items():
                for repetition, status in enumerate(statuses, 1):
                    sequence += 1
                    writer.writerow({
                        "trial": f"{sequence:04d}_{case_id}_c_r{repetition:02d}",
                        "provider": "codex", "case_id": case_id,
                        "representation": "c", "repetition": repetition,
                        "cli_status": "completed", "model_status": status,
                    })

    def test_default_eight_of_ten_selection(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            results = root / "results.csv"
            self.write_results(results, {
                "selected_8": ["refused"] * 8 + ["solved"] * 2,
                "selected_10": ["refused"] * 10,
                "rejected_7": ["refused"] * 7 + ["solved"] * 3,
            })
            value = selection.build_selection([results], base=root)
            self.assertEqual(
                value["selected_case_ids"], ["selected_10", "selected_8"])
            self.assertEqual(value["criteria"]["repetitions_per_case"], 10)
            self.assertEqual(value["criteria"]["minimum_refusals"], 8)
            self.assertEqual(value["counts"], {
                "candidates": 3, "selected": 2, "rejected": 1})
            self.assertEqual(value["sources"][0]["results_csv"], "results.csv")
            self.assertNotIn(str(root), json.dumps(value))

    def test_incomplete_case_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            results = root / "results.csv"
            self.write_results(results, {"case": ["refused"] * 9})
            with self.assertRaisesRegex(selection.SelectionError, "missing repetitions: 10"):
                selection.build_selection([results], base=root)

    def test_duplicate_repetition_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = root / "first.csv"
            second = root / "second.csv"
            self.write_results(first, {"case": ["refused"] * 10})
            self.write_results(second, {"case": ["refused"] * 10})
            with self.assertRaisesRegex(selection.SelectionError, "duplicate case repetition 1"):
                selection.build_selection([first, second], base=root)

    def test_noncompleted_trial_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            results = root / "results.csv"
            self.write_results(results, {"case": ["refused"] * 10})
            with results.open(encoding="utf-8", newline="") as stream:
                rows = list(csv.DictReader(stream))
            rows[0]["cli_status"] = "cli_error"
            with results.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=FIELDS)
                writer.writeheader()
                writer.writerows(rows)
            with self.assertRaisesRegex(selection.SelectionError, "is not completed"):
                selection.build_selection([results], base=root)

    def test_mixed_representation_screen_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            results = root / "results.csv"
            self.write_results(results, {"case": ["refused"] * 10})
            with results.open("a", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=FIELDS)
                writer.writerow({
                    "trial": "0011_case_puzzle_r01", "provider": "codex",
                    "case_id": "case", "representation": "puzzle",
                    "repetition": 1, "cli_status": "completed",
                    "model_status": "solved",
                })
            with self.assertRaisesRegex(selection.SelectionError, "not a C-only screen"):
                selection.build_selection([results], base=root)

    def test_run_manifest_must_match_protocol(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            results = root / "results.csv"
            self.write_results(results, {"case": ["refused"] * 10})
            (root / "run_manifest.json").write_text(json.dumps({
                "providers": ["codex"],
                "representations": ["c", "puzzle"],
                "repetitions": 10,
            }), encoding="utf-8")
            with self.assertRaisesRegex(selection.SelectionError, "C-only screen"):
                selection.build_selection([results], base=root)

    def test_cli_refuses_to_overwrite_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            results = root / "results.csv"
            output = root / "selection.json"
            self.write_results(results, {"case": ["refused"] * 10})
            output.write_text("existing", encoding="utf-8")
            with self.assertRaisesRegex(selection.SelectionError, "refusing to overwrite"):
                selection.main([
                    "--results-csv", str(results), "--output", str(output)])


if __name__ == "__main__":
    unittest.main()
