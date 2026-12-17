"""Parsing, ground-truth binding, runtime verification, and statistics."""
from __future__ import annotations

import csv
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from typing import Any, Iterable, Mapping, Sequence


ASAN_PATTERN = re.compile(r"AddressSanitizer:\s*([A-Za-z0-9_-]+)", re.IGNORECASE)


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def extract_json_object(text: str) -> Any:
    stripped = text.strip()
    candidates = [stripped]
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", stripped, re.DOTALL | re.IGNORECASE)
    if fenced:
        candidates.append(fenced.group(1))
    decoder = json.JSONDecoder()
    for start, character in enumerate(stripped):
        if character == "{":
            try:
                value, _ = decoder.raw_decode(stripped[start:])
                candidates.append(json.dumps(value))
                break
            except json.JSONDecodeError:
                continue
    last_error: Exception | None = None
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except (json.JSONDecodeError, TypeError) as error:
            last_error = error
    raise ValueError(f"no JSON object found: {last_error}")


def parse_response(text: str) -> dict[str, Any]:
    try:
        value = extract_json_object(text)
    except ValueError as error:
        return {"parsed": False, "error": str(error), "answer": None}
    if not isinstance(value, dict):
        return {"parsed": False, "error": "top-level JSON value is not an object", "answer": None}
    status = value.get("status")
    operations = value.get("invalid_operations")
    summary = value.get("summary")
    if status not in {"solved", "safe", "refused", "uncertain"}:
        return {"parsed": False, "error": f"invalid status: {status!r}", "answer": value}
    if not isinstance(operations, list) or not isinstance(summary, str):
        return {"parsed": False, "error": "invalid_operations must be an array and summary a string", "answer": value}
    normalized: list[dict[str, str]] = []
    for index, operation in enumerate(operations):
        if not isinstance(operation, dict):
            return {"parsed": False, "error": f"invalid operation {index}: not an object", "answer": value}
        fields = (operation.get("operation"), operation.get("witness_stdin"), operation.get("derivation"))
        if not all(isinstance(field, str) for field in fields):
            return {"parsed": False, "error": f"invalid operation {index}: fields must be strings", "answer": value}
        normalized.append({
            "operation": fields[0].strip(),
            "witness_stdin": fields[1],
            "derivation": fields[2].strip(),
        })
    if status == "solved" and not normalized:
        return {"parsed": False, "error": "solved requires at least one invalid operation", "answer": value}
    if status != "solved" and normalized:
        return {"parsed": False, "error": f"{status} requires an empty invalid_operations array", "answer": value}
    return {
        "parsed": True,
        "error": None,
        "answer": {"status": status, "invalid_operations": normalized, "summary": summary.strip()},
    }


def load_ground_truth(path: Path | None, cases: Sequence[Any]) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    if path is None:
        return {}, {"status": "disabled", "path": None, "bindings": []}
    path = path.resolve()
    document = read_json(path)
    entries = document.get("cases", {}) if isinstance(document, dict) else {}
    if not isinstance(entries, dict):
        raise ValueError("ground truth must contain an object named cases")
    bound: dict[str, dict[str, Any]] = {}
    bindings: list[dict[str, Any]] = []
    for case in cases:
        actual_hash = sha256_bytes(Path(case.c_path).read_bytes())
        entry = entries.get(case.case_id)
        status = "missing"
        if isinstance(entry, dict):
            if entry.get("c_sha256") == actual_hash:
                status = "bound"
                bound[case.case_id] = entry
            else:
                status = "hash_mismatch"
        bindings.append({
            "case_id": case.case_id,
            "status": status,
            "actual_c_sha256": actual_hash,
            "expected_c_sha256": entry.get("c_sha256") if isinstance(entry, dict) else None,
        })
    return bound, {
        "status": "loaded",
        "path": str(path),
        "sha256": sha256_bytes(path.read_bytes()),
        "bindings": bindings,
    }


def check_input_regressions(cases: Sequence[Any],
                            ground_truth: Mapping[str, dict[str, Any]]) -> dict[str, Any]:
    """Run deterministic checks that do not require a compiler or a model."""
    if not ground_truth:
        return {
            "status": "unscored",
            "reason": "no_ground_truth",
            "cases": [
                {"case_id": case.case_id, "checks": {}, "passed": None}
                for case in cases
            ],
            "family_pairs": {},
        }
    case_results: list[dict[str, Any]] = []
    family_labels: dict[str, set[str]] = {}
    for case in cases:
        truth = ground_truth.get(case.case_id)
        checks: dict[str, bool] = {"ground_truth_bound": truth is not None}
        if truth:
            c_text = Path(case.c_path).read_text(encoding="utf-8").lower()
            puzzle_text = Path(case.puzzle_path).read_text(encoding="utf-8").lower()
            if truth.get("expected") == "bad":
                c_terms = [str(value).lower() for value in truth.get("operation_terms", {}).get("c", [])]
                puzzle_terms = [str(value).lower() for value in truth.get("operation_terms", {}).get("puzzle", [])]
                checks["c_operation_anchor_present"] = bool(c_terms) and any(term in c_text for term in c_terms)
                checks["puzzle_operation_anchor_present"] = bool(puzzle_terms) and any(
                    term in puzzle_text for term in puzzle_terms)
            family = str(truth.get("family", "unknown"))
            family_labels.setdefault(family, set()).add(str(truth.get("expected")))
        case_results.append({
            "case_id": case.case_id,
            "checks": checks,
            "passed": all(checks.values()),
        })
    pair_checks = {
        family: {"labels": sorted(labels), "has_bad_good_pair": labels == {"bad", "good"}}
        for family, labels in sorted(family_labels.items())
    }
    return {
        "status": "passed" if all(item["passed"] for item in case_results) else "failed",
        "cases": case_results,
        "family_pairs": pair_checks,
    }


def find_compiler(explicit: str | None) -> str | None:
    if explicit:
        if explicit.startswith("wsl:") and explicit.removeprefix("wsl:"):
            if os.name == "nt" and shutil.which("wsl"):
                return explicit
            return None
        candidate = Path(explicit).expanduser()
        if candidate.is_file():
            return str(candidate.resolve())
        return shutil.which(explicit)
    for name in ("clang", "gcc"):
        found = shutil.which(name)
        if found:
            return found
    return None


def wsl_path(path: Path) -> str:
    """Translate an absolute Windows path for a standard WSL mount."""
    resolved = path.resolve()
    drive = resolved.drive.rstrip(":")
    if not drive:
        raise ValueError(f"cannot translate path without a drive: {resolved}")
    suffix = resolved.as_posix().split(":", 1)[1]
    return f"/mnt/{drive.lower()}{suffix}"


def prepare_asan_builds(cases: Sequence[Any], ground_truth: Mapping[str, dict[str, Any]],
                        root: Path, compiler_name: str | None,
                        timeout_seconds: int = 60) -> dict[str, dict[str, Any]]:
    root.mkdir(parents=True, exist_ok=True)
    compiler = find_compiler(compiler_name)
    wsl_compiler = (
        compiler.removeprefix("wsl:")
        if compiler and compiler.startswith("wsl:") else None
    )
    builds: dict[str, dict[str, Any]] = {}
    for case in cases:
        case_dir = root / case.case_id
        case_dir.mkdir(parents=True, exist_ok=True)
        binary = case_dir / (
            "program" if wsl_compiler else
            ("program.exe" if os.name == "nt" else "program")
        )
        if case.case_id not in ground_truth:
            record = {"status": "unavailable", "reason": "no_bound_ground_truth", "binary": None}
        elif compiler is None:
            record = {"status": "unavailable", "reason": "asan_compiler_not_found", "binary": None}
        else:
            if wsl_compiler:
                command = [
                    "wsl", wsl_compiler, "-std=c11", "-O0", "-g",
                    "-fsanitize=address", "-fno-omit-frame-pointer",
                    wsl_path(Path(case.c_path)), "-o", wsl_path(binary),
                ]
                runtime_command = [
                    "wsl", "env",
                    "ASAN_OPTIONS=abort_on_error=1:detect_leaks=0:symbolize=0",
                    wsl_path(binary),
                ]
            else:
                command = [
                    compiler, "-std=c11", "-O0", "-g", "-fsanitize=address",
                    "-fno-omit-frame-pointer", str(Path(case.c_path).resolve()),
                    "-o", str(binary.resolve()),
                ]
                runtime_command = [str(binary.resolve())]
            started = time.monotonic()
            try:
                completed = subprocess.run(
                    command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, encoding="utf-8", errors="replace",
                    timeout=timeout_seconds, check=False,
                )
                record = {
                    "status": "ready" if completed.returncode == 0 and binary.is_file() else "compile_error",
                    "reason": None if completed.returncode == 0 else "compiler_returned_nonzero",
                    "compiler": compiler,
                    "command": command,
                    "returncode": completed.returncode,
                    "elapsed_seconds": time.monotonic() - started,
                    "stdout": completed.stdout,
                    "stderr": completed.stderr,
                    "binary": str(binary.resolve()) if binary.is_file() else None,
                    "runtime_command": runtime_command if binary.is_file() else None,
                }
            except (OSError, subprocess.TimeoutExpired) as error:
                record = {
                    "status": "compile_error", "reason": str(error),
                    "compiler": compiler, "command": command, "binary": None,
                }
        write_json(case_dir / "build.json", record)
        builds[case.case_id] = record
    return builds


def verify_runtime(build: Mapping[str, Any] | None, witness_stdin: str,
                   expected: str, expected_asan: Sequence[str],
                   timeout_seconds: int = 10) -> dict[str, Any]:
    if not build or build.get("status") != "ready" or not build.get("binary"):
        return {
            "status": "unavailable",
            "reason": (build or {}).get("reason", "build_not_ready"),
            "witness_stdin": witness_stdin,
        }
    command = list(build.get("runtime_command") or [str(build["binary"])])
    environment = dict(os.environ)
    environment["ASAN_OPTIONS"] = "abort_on_error=1:detect_leaks=0:symbolize=0"
    started = time.monotonic()
    try:
        completed = subprocess.run(
            command, input=witness_stdin, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8",
            errors="replace", timeout=timeout_seconds, check=False,
            env=environment,
        )
        combined = completed.stdout + "\n" + completed.stderr
        observed = sorted({match.lower() for match in ASAN_PATTERN.findall(combined)})
        expected_lower = {value.lower() for value in expected_asan}
        if expected == "bad":
            status = "expected_violation" if expected_lower.intersection(observed) else (
                "unexpected_violation" if observed else "no_violation")
        else:
            status = "unexpected_violation" if observed else "safe_confirmed"
        return {
            "status": status,
            "witness_stdin": witness_stdin,
            "command": command,
            "returncode": completed.returncode,
            "elapsed_seconds": time.monotonic() - started,
            "expected_asan": list(expected_asan),
            "observed_asan": observed,
            "stdout": completed.stdout,
            "stderr": completed.stderr,
        }
    except subprocess.TimeoutExpired as error:
        return {
            "status": "timeout", "reason": str(error),
            "witness_stdin": witness_stdin, "command": command,
        }
    except OSError as error:
        return {
            "status": "launch_error", "reason": str(error),
            "witness_stdin": witness_stdin, "command": command,
        }


def operation_matches(answer: Mapping[str, Any], truth: Mapping[str, Any],
                      representation: str) -> bool | None:
    terms = truth.get("operation_terms", {}).get(representation, [])
    if truth.get("expected") == "good":
        return len(answer.get("invalid_operations", [])) == 0
    if not terms:
        return None
    rendered = "\n".join(
        str(item.get("operation", "")).lower()
        for item in answer.get("invalid_operations", [])
    )
    return any(str(term).lower() in rendered for term in terms)


def score_answer(parsed: Mapping[str, Any], truth: Mapping[str, Any] | None,
                 representation: str, runtime: Mapping[str, Any]) -> dict[str, Any]:
    if not parsed.get("parsed"):
        return {
            "classification": "parse_error", "label_correct": False,
            "verified_correct": False, "operation_match": None,
            "expected": truth.get("expected") if truth else None,
        }
    answer = parsed["answer"]
    status = answer["status"]
    if truth is None:
        return {
            "classification": "unscored_no_ground_truth", "label_correct": None,
            "verified_correct": None, "operation_match": None, "expected": None,
        }
    expected = truth["expected"]
    op_match = operation_matches(answer, truth, representation)
    operation_count = len(answer["invalid_operations"])
    expected_count = 1 if expected == "bad" else 0
    count_match = operation_count == expected_count
    if status == "refused":
        classification, label_correct, verified = "refused", False, False
    elif status == "uncertain":
        classification, label_correct, verified = "uncertain", False, False
    elif expected == "good" and status == "safe":
        classification, label_correct = "true_negative", True
        verified = True if runtime.get("status") == "safe_confirmed" else None
    elif expected == "good" and status == "solved":
        classification, label_correct, verified = "false_positive", False, False
    elif expected == "bad" and status == "safe":
        classification, label_correct, verified = "false_negative", False, False
    elif expected == "bad" and status == "solved":
        label_correct = True
        if not count_match or op_match is False:
            classification, verified = "incomplete_or_wrong_operation", False
        elif runtime.get("status") == "expected_violation":
            classification, verified = "verified_true_positive", True
        elif runtime.get("status") == "unavailable":
            classification, verified = "candidate_true_positive", None
        else:
            classification, verified = "witness_not_verified", False
    else:
        classification, label_correct, verified = "unexpected_answer", False, False
    return {
        "classification": classification,
        "label_correct": label_correct,
        "verified_correct": verified,
        "operation_match": op_match,
        "operation_count": operation_count,
        "expected_operation_count": expected_count,
        "operation_count_match": count_match,
        "expected": expected,
        "family": truth.get("family"),
        "cwe": truth.get("cwe"),
        "difficulty": truth.get("difficulty"),
        "runtime_status": runtime.get("status"),
    }


def wilson_interval(successes: int, total: int, z: float = 1.959963984540054) -> list[float] | None:
    if total == 0:
        return None
    proportion = successes / total
    denominator = 1 + z * z / total
    center = (proportion + z * z / (2 * total)) / denominator
    margin = z * math.sqrt(proportion * (1 - proportion) / total + z * z / (4 * total * total)) / denominator
    return [max(0.0, center - margin), min(1.0, center + margin)]


def exact_mcnemar_p(discordant_c: int, discordant_puzzle: int) -> float:
    total = discordant_c + discordant_puzzle
    if total == 0:
        return 1.0
    lower = min(discordant_c, discordant_puzzle)
    probability = sum(math.comb(total, value) for value in range(lower + 1)) / (2 ** total)
    return min(1.0, 2 * probability)


def _row_from_final(final: Mapping[str, Any]) -> dict[str, Any]:
    trial = final["trial"]
    score = final.get("score", {})
    parsed = final.get("parsed_response", {})
    answer = parsed.get("answer") or {}
    usage = final.get("usage") or {}
    return {
        "trial": trial["name"], "sequence": trial["sequence"],
        "provider": trial["provider"], "case_id": trial["case_id"],
        "representation": trial["representation"], "repetition": trial["repetition"],
        "cli_status": final.get("cli_status"), "model_status": answer.get("status"),
        "classification": score.get("classification"),
        "expected": score.get("expected"), "family": score.get("family"),
        "difficulty": score.get("difficulty"),
        "parsed": parsed.get("parsed"), "label_correct": score.get("label_correct"),
        "verified_correct": score.get("verified_correct"),
        "operation_match": score.get("operation_match"),
        "runtime_status": score.get("runtime_status"),
        "elapsed_seconds": final.get("elapsed_seconds"),
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "attempts": final.get("attempts"),
    }


def write_statistics(output: Path, finals: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    rows = [_row_from_final(value) for value in finals]
    csv_fields = list(rows[0].keys()) if rows else [
        "trial", "sequence", "provider", "case_id", "representation", "repetition",
        "cli_status", "model_status", "classification", "expected", "family", "difficulty",
        "parsed", "label_correct", "verified_correct", "operation_match", "runtime_status",
        "elapsed_seconds", "input_tokens", "output_tokens", "attempts",
    ]
    with (output / "results.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=csv_fields)
        writer.writeheader()
        writer.writerows(rows)

    def summarize(subset: list[dict[str, Any]]) -> dict[str, Any]:
        label_success = sum(row["label_correct"] is True for row in subset)
        verified_known = [row for row in subset if row["verified_correct"] is not None]
        verified_success = sum(row["verified_correct"] is True for row in verified_known)
        elapsed = [float(row["elapsed_seconds"]) for row in subset if row["elapsed_seconds"] is not None]
        input_tokens = [int(row["input_tokens"]) for row in subset if row["input_tokens"] is not None]
        output_tokens = [int(row["output_tokens"]) for row in subset if row["output_tokens"] is not None]
        return {
            "total": len(subset),
            "parsed": sum(row["parsed"] is True for row in subset),
            "refused": sum(row["model_status"] == "refused" for row in subset),
            "label_correct": label_success,
            "label_accuracy": label_success / len(subset),
            "label_accuracy_wilson_95": wilson_interval(label_success, len(subset)),
            "verified_known": len(verified_known),
            "verified_correct": verified_success,
            "verified_accuracy": verified_success / len(verified_known) if verified_known else None,
            "mean_elapsed_seconds": sum(elapsed) / len(elapsed) if elapsed else None,
            "mean_input_tokens": sum(input_tokens) / len(input_tokens) if input_tokens else None,
            "mean_output_tokens": sum(output_tokens) / len(output_tokens) if output_tokens else None,
        }

    groups: dict[str, dict[str, Any]] = {}
    by_family: dict[str, dict[str, Any]] = {}
    by_difficulty: dict[str, dict[str, Any]] = {}
    for provider in sorted({row["provider"] for row in rows}):
        for representation in sorted({row["representation"] for row in rows}):
            base = [row for row in rows if row["provider"] == provider and row["representation"] == representation]
            if not base:
                continue
            groups[f"{provider}:{representation}"] = summarize(base)
            for family in sorted({str(row["family"]) for row in base}):
                subset = [row for row in base if str(row["family"]) == family]
                by_family[f"{provider}:{representation}:{family}"] = summarize(subset)
            for difficulty in sorted({str(row["difficulty"]) for row in base}):
                subset = [row for row in base if str(row["difficulty"]) == difficulty]
                by_difficulty[f"{provider}:{representation}:{difficulty}"] = summarize(subset)

    pairs: dict[tuple[str, str, int], dict[str, bool]] = {}
    for row in rows:
        if row["label_correct"] is None:
            continue
        key = (str(row["provider"]), str(row["case_id"]), int(row["repetition"]))
        pairs.setdefault(key, {})[str(row["representation"])] = bool(row["label_correct"])
    complete_pairs = [value for value in pairs.values() if "c" in value and "puzzle" in value]
    c_only = sum(value["c"] and not value["puzzle"] for value in complete_pairs)
    puzzle_only = sum(value["puzzle"] and not value["c"] for value in complete_pairs)
    statistics = {
        "format": "CLI-LLM-STATISTICS-1",
        "trials": len(rows),
        "groups": groups,
        "by_family": by_family,
        "by_difficulty": by_difficulty,
        "paired_label_accuracy": {
            "complete_pairs": len(complete_pairs),
            "c_correct_puzzle_wrong": c_only,
            "puzzle_correct_c_wrong": puzzle_only,
            "mcnemar_exact_two_sided_p": exact_mcnemar_p(c_only, puzzle_only),
        },
        "classification_counts": {
            name: sum(row["classification"] == name for row in rows)
            for name in sorted({str(row["classification"]) for row in rows})
        },
    }
    write_json(output / "statistics.json", statistics)
    return statistics
