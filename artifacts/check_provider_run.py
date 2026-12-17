#!/usr/bin/env python3
"""Check whether a provider run follows a published experiment protocol."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def load_json(path: Path) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ValueError(f"missing file: {path}") from error
    except json.JSONDecodeError as error:
        raise ValueError(f"invalid JSON in {path}: {error}") from error
    if not isinstance(document, dict):
        raise ValueError(f"expected a JSON object in {path}")
    return document


def check_provider_run(experiment: dict[str, Any], run: dict[str, Any]) -> list[str]:
    errors: list[str] = []

    def equal(label: str, actual: Any, expected: Any) -> None:
        if actual != expected:
            errors.append(f"{label}: expected {expected!r}, found {actual!r}")

    design = experiment.get("design", {})
    protocol = experiment.get("protocol", {})
    expected_cases = experiment.get("cases", [])

    providers = run.get("providers")
    if not isinstance(providers, list) or len(providers) != 1:
        errors.append("providers: expected exactly one provider")

    equal("representations", run.get("representations"), design.get("representations"))
    equal("repetitions", run.get("repetitions"), design.get("repetitions"))
    equal("seed", run.get("seed"), design.get("seed"))
    equal(
        "representation_order",
        run.get("representation_order"),
        design.get("representation_order"),
    )
    equal(
        "prompt_template_sha256",
        run.get("prompt_template_sha256"),
        protocol.get("prompt_template_sha256"),
    )
    equal(
        "response_schema_sha256",
        run.get("response_schema_sha256"),
        protocol.get("response_schema_sha256"),
    )

    ground_truth = run.get("ground_truth")
    expected_ground_truth = design.get("ground_truth_during_trials")
    actual_ground_truth = not (
        isinstance(ground_truth, dict) and ground_truth.get("status") == "disabled"
    )
    equal("ground_truth_during_trials", actual_ground_truth, expected_ground_truth)

    actual_cases = run.get("cases")
    if not isinstance(actual_cases, list):
        errors.append("cases: expected a list")
        actual_cases = []
    expected_order = [case.get("case_id") for case in expected_cases]
    actual_order = [case.get("case_id") for case in actual_cases]
    equal("case order", actual_order, expected_order)
    equal("input_order", run.get("input_order"), expected_order)

    actual_by_id = {
        case.get("case_id"): case
        for case in actual_cases
        if isinstance(case, dict) and isinstance(case.get("case_id"), str)
    }
    for expected in expected_cases:
        case_id = expected.get("case_id")
        actual = actual_by_id.get(case_id)
        if actual is None:
            continue
        equal(
            f"{case_id}.c_sha256",
            actual.get("c_sha256"),
            expected.get("c_sha256"),
        )
        equal(
            f"{case_id}.puzzle_sha256",
            actual.get("puzzle_sha256"),
            expected.get("puzzle_sha256"),
        )

    representations = design.get("representations")
    repetitions = design.get("repetitions")
    if (
        isinstance(expected_cases, list)
        and isinstance(representations, list)
        and isinstance(repetitions, int)
    ):
        expected_trials = len(expected_cases) * len(representations) * repetitions
        equal("trial_count", run.get("trial_count"), expected_trials)
        trial_order = run.get("trial_order")
        if not isinstance(trial_order, list) or len(trial_order) != expected_trials:
            actual_count = len(trial_order) if isinstance(trial_order, list) else None
            errors.append(
                f"trial_order length: expected {expected_trials!r}, found {actual_count!r}"
            )

    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("experiment", type=Path)
    parser.add_argument("provider_run", type=Path)
    args = parser.parse_args()

    try:
        experiment = load_json(args.experiment)
        run = load_json(args.provider_run / "run_manifest.json")
        errors = check_provider_run(experiment, run)
    except ValueError as error:
        errors = [str(error)]
        run = {}

    provider = None
    providers = run.get("providers")
    if isinstance(providers, list) and len(providers) == 1:
        provider = providers[0]
    model = run.get(provider, {}).get("model") if isinstance(provider, str) else None
    result = {
        "status": "PASS" if not errors else "FAIL",
        "provider": provider,
        "model": model,
        "errors": errors,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
