from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import check_provider_run


def experiment() -> dict:
    return {
        "design": {
            "representations": ["c", "puzzle"],
            "repetitions": 3,
            "seed": 7,
            "representation_order": "counterbalanced",
            "ground_truth_during_trials": False,
        },
        "protocol": {
            "prompt_template_sha256": "prompt-hash",
            "response_schema_sha256": "schema-hash",
        },
        "cases": [
            {"case_id": "case-a", "c_sha256": "c-a", "puzzle_sha256": "p-a"},
            {"case_id": "case-b", "c_sha256": "c-b", "puzzle_sha256": "p-b"},
        ],
    }


def run() -> dict:
    return {
        "providers": ["claude"],
        "claude": {"model": "fable"},
        "representations": ["c", "puzzle"],
        "repetitions": 3,
        "seed": 7,
        "representation_order": "counterbalanced",
        "prompt_template_sha256": "prompt-hash",
        "response_schema_sha256": "schema-hash",
        "ground_truth": {"status": "disabled"},
        "input_order": ["case-a", "case-b"],
        "cases": [
            {"case_id": "case-a", "c_sha256": "c-a", "puzzle_sha256": "p-a"},
            {"case_id": "case-b", "c_sha256": "c-b", "puzzle_sha256": "p-b"},
        ],
        "trial_count": 12,
        "trial_order": [f"trial-{index}" for index in range(12)],
    }


class CheckProviderRunTests(unittest.TestCase):
    def test_matching_run_passes(self):
        self.assertEqual(check_provider_run.check_provider_run(experiment(), run()), [])

    def test_changed_input_and_protocol_fail(self):
        candidate = deepcopy(run())
        candidate["prompt_template_sha256"] = "different"
        candidate["cases"][1]["puzzle_sha256"] = "different"

        errors = check_provider_run.check_provider_run(experiment(), candidate)

        self.assertTrue(any("prompt_template_sha256" in error for error in errors))
        self.assertTrue(any("case-b.puzzle_sha256" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
