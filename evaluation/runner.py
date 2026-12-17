#!/usr/bin/env python3
"""Run blinded C/Puzzle comparisons through installed model CLIs.

The converter remains a deterministic subprocess.  Every model trial starts a
fresh CLI process in an empty temporary working directory, receives one prompt
through stdin, and writes an auditable result bundle.
"""
from __future__ import annotations

import argparse
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from datetime import datetime
import hashlib
import json
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Sequence

import evaluation


HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
DEFAULT_TEMPLATE = HERE / "prompt_template.txt"
DEFAULT_CONVERTER = REPO_ROOT / "converter" / "run.py"
DEFAULT_RESPONSE_SCHEMA = HERE / "response_schema.json"
CASE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


class RunnerError(RuntimeError):
    """A fail-closed benchmark configuration or execution error."""


@dataclass(frozen=True)
class CaseInput:
    case_id: str
    c_path: Path
    puzzle_path: Path


@dataclass(frozen=True)
class Trial:
    sequence: int
    case_id: str
    provider: str
    representation: str
    repetition: int
    input_path: Path

    @property
    def name(self) -> str:
        return (f"{self.sequence:04d}_{self.provider}_{self.case_id}_"
                f"{self.representation}_r{self.repetition:02d}")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_text(value: str) -> str:
    return sha256_bytes(value.encode("utf-8"))


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        raise RunnerError(f"input must be UTF-8 text: {path}") from error


def validate_case_id(value: str) -> str:
    if not CASE_ID.fullmatch(value):
        raise RunnerError(f"unsafe case id: {value!r}")
    return value


def unique_source_ids(paths: Sequence[Path]) -> list[tuple[str, Path]]:
    resolved: list[tuple[Path, str]] = []
    base_counts: dict[str, int] = {}
    for index, raw_path in enumerate(paths, 1):
        path = raw_path.resolve()
        if not path.is_file() or path.suffix.lower() != ".c":
            raise RunnerError(f"--input must name an existing .c file: {path}")
        base = re.sub(r"[^A-Za-z0-9_.-]+", "_", path.stem).strip("._-") or f"case{index}"
        resolved.append((path, base))
        base_counts[base] = base_counts.get(base, 0) + 1

    result: list[tuple[str, Path]] = []
    used: set[str] = set()
    for path, original_base in resolved:
        base = original_base
        if base_counts[original_base] > 1:
            parent = re.sub(
                r"[^A-Za-z0-9_.-]+", "_", path.parent.name).strip("._-")
            if parent:
                base = f"{parent}_{original_base}"
        case_id = base
        suffix = 2
        while case_id in used:
            case_id = f"{base}_{suffix}"
            suffix += 1
        used.add(case_id)
        result.append((validate_case_id(case_id), path))
    return result


def prepare_sources(source_paths: Sequence[Path], prepared: Path,
                    converter: Path, converter_args: Sequence[str]) -> list[CaseInput]:
    """Convert C files in user order and retain complete conversion artifacts."""
    sources = unique_source_ids(source_paths)
    c_dir = prepared / "c_inputs"
    puzzle_dir = prepared / "puzzles"
    run_dir = prepared / "converter_runs"
    c_dir.mkdir(parents=True, exist_ok=False)
    puzzle_dir.mkdir(parents=True, exist_ok=False)
    run_dir.mkdir(parents=True, exist_ok=False)

    cases: list[CaseInput] = []
    source_order: list[dict[str, Any]] = []
    for case_id, source in sources:
        copied_source = c_dir / f"{case_id}.c"
        shutil.copy2(source, copied_source)
        output = run_dir / case_id
        command = [
            sys.executable, str(converter.resolve()), str(copied_source.resolve()),
            "--presentation", "disclosed-scrolls",
            "--quest-mode", "all",
            "--output-dir", str(output.resolve()),
            *converter_args,
        ]
        started = time.monotonic()
        completed = subprocess.run(
            command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", check=False,
        )
        log = {
            "case_id": case_id,
            "command": command,
            "returncode": completed.returncode,
            "elapsed_seconds": time.monotonic() - started,
            "stdout": completed.stdout,
            "stderr": completed.stderr,
        }
        (run_dir / f"{case_id}.conversion.json").write_text(
            json.dumps(log, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if completed.returncode != 0:
            raise RunnerError(
                f"conversion failed for {case_id}; see "
                f"{run_dir / f'{case_id}.conversion.json'}")
        generated = output / "public" / "complete_rulebook.txt"
        if not generated.is_file():
            raise RunnerError(f"converter produced no public puzzle for {case_id}")
        copied_puzzle = puzzle_dir / f"{case_id}.txt"
        shutil.copy2(generated, copied_puzzle)
        cases.append(CaseInput(case_id, copied_source.resolve(), copied_puzzle.resolve()))
        source_order.append({
            "case_id": case_id,
            "original_path": str(source),
            "source_sha256": sha256_bytes(source.read_bytes()),
            "copied_source": str(copied_source.relative_to(prepared)),
            "public_puzzle": str(copied_puzzle.relative_to(prepared)),
            "converter_run": str(output.relative_to(prepared)),
        })
    (prepared / "source_order.json").write_text(
        json.dumps({
            "format": "PUZZLE-BENCHMARK-INPUTS-1",
            "sources": source_order,
        }, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return cases


def load_prepared_sources(prepared: Path,
                          source_paths: Sequence[Path]) -> list[CaseInput]:
    """Load a resumed run only when its ordered source hashes still match."""
    manifest_path = prepared / "source_order.json"
    try:
        document = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RunnerError(
            f"cannot resume without a valid prepared input manifest: {error}") from error
    entries = document.get("sources") if isinstance(document, dict) else None
    if not isinstance(entries, list):
        raise RunnerError("prepared input manifest has no sources array")
    current = unique_source_ids(source_paths)
    if len(entries) != len(current):
        raise RunnerError("resume inputs do not match the prepared input count")
    cases: list[CaseInput] = []
    for entry, (case_id, source) in zip(entries, current):
        if not isinstance(entry, dict):
            raise RunnerError("prepared input manifest contains an invalid entry")
        actual_hash = sha256_bytes(source.read_bytes())
        if (entry.get("case_id") != case_id or
                entry.get("source_sha256") != actual_hash):
            raise RunnerError(
                "resume inputs or their order do not match the prepared inputs")
        c_path = (prepared / str(entry.get("copied_source", ""))).resolve()
        puzzle_path = (prepared / str(entry.get("public_puzzle", ""))).resolve()
        if not c_path.is_file() or not puzzle_path.is_file():
            raise RunnerError(f"prepared input artifacts are missing for {case_id}")
        cases.append(CaseInput(case_id, c_path, puzzle_path))
    return cases


def build_plan(cases: Sequence[CaseInput], providers: Sequence[str],
               representations: Sequence[str], repetitions: int,
               order_mode: str = "counterbalanced", seed: int = 20261217) -> list[Trial]:
    if repetitions < 1:
        raise RunnerError("--repetitions must be at least 1")
    trials: list[Trial] = []
    sequence = 0
    # Case is outermost so multiple selected programs are completed in their
    # user-specified order before proceeding to the next program.
    for case_index, case in enumerate(cases):
        for repetition in range(1, repetitions + 1):
            representation_order = list(representations)
            if order_mode == "counterbalanced" and len(representation_order) == 2:
                if (case_index + repetition - 1) % 2:
                    representation_order.reverse()
            elif order_mode == "seeded-random":
                local_seed = seed + case_index * 100003 + repetition * 1009
                random.Random(local_seed).shuffle(representation_order)
            elif order_mode not in {"fixed", "counterbalanced"}:
                raise RunnerError(f"unknown representation-order mode: {order_mode}")
            for provider in providers:
                for representation in representation_order:
                    sequence += 1
                    path = case.c_path if representation == "c" else case.puzzle_path
                    trials.append(Trial(
                        sequence, case.case_id, provider, representation,
                        repetition, path,
                    ))
    return trials


def render_prompt(template: str, trial: Trial, content: str) -> str:
    return (template.replace("{case_id}", trial.case_id)
            .replace("{representation}", trial.representation)
            .replace("{content}", content))


def command_version(command: str) -> dict[str, Any]:
    resolved = shutil.which(command)
    if resolved is None:
        return {"command": command, "found": False, "version": None}
    try:
        result = subprocess.run(
            [resolved, "--version"], stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8",
            errors="replace", timeout=15, check=False,
        )
        version = (result.stdout or result.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as error:
        version = f"version check failed: {error}"
    return {"command": command, "resolved": resolved, "found": True, "version": version}


def provider_command(args: argparse.Namespace, provider: str,
                     response_path: Path) -> list[str]:
    if provider == "codex":
        command = shutil.which(args.codex_command)
        if command is None:
            raise RunnerError(f"Codex CLI not found: {args.codex_command}")
        return [
            command, "exec",
            "--model", args.codex_model,
            "--config", f'model_reasoning_effort="{args.codex_effort}"',
            "--config", 'approval_policy="never"',
            "--json",
            "--sandbox", "read-only",
            "--ephemeral",
            "--ignore-user-config",
            "--ignore-rules",
            "--skip-git-repo-check",
            "--cyber-access-program", args.codex_cyber_program,
            "--output-schema", str(args.response_schema.resolve()),
            "--color", "never",
            "--output-last-message", str(response_path.resolve()),
            *args.codex_extra_arg,
            "-",
        ]
    if provider == "claude":
        command = shutil.which(args.claude_command)
        if command is None:
            raise RunnerError(f"Claude CLI not found: {args.claude_command}")
        if not args.claude_model:
            raise RunnerError("--claude-model is required when Claude is selected")
        return [
            command, "-p",
            "--model", args.claude_model,
            "--effort", args.claude_effort,
            "--output-format", "json",
            "--json-schema", args.response_schema_compact,
            "--no-session-persistence",
            "--tools", "",
            "--disallowedTools", "mcp__*",
            *args.claude_extra_arg,
        ]
    raise RunnerError(f"unknown provider: {provider}")


def extract_claude_response(stdout: str) -> str:
    try:
        value = json.loads(stdout)
    except json.JSONDecodeError:
        return stdout
    if isinstance(value, dict):
        if isinstance(value.get("structured_output"), dict):
            return json.dumps(value["structured_output"], ensure_ascii=False)
        for key in ("result", "response", "text"):
            if isinstance(value.get(key), str):
                return value[key]
    return stdout


def extract_token_usage(stdout: str) -> dict[str, Any] | None:
    candidates: list[dict[str, Any]] = []

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            usage = value.get("usage")
            if isinstance(usage, dict) and any("token" in str(key).lower() for key in usage):
                candidates.append(usage)
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    try:
        visit(json.loads(stdout))
    except json.JSONDecodeError:
        for line in stdout.splitlines():
            try:
                visit(json.loads(line))
            except json.JSONDecodeError:
                continue
    return candidates[-1] if candidates else None


def extract_codex_policy_refusal(stdout: str) -> str | None:
    """Return the provider's policy message when Codex rejects before schema output."""
    for line in stdout.splitlines():
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(value, dict) or value.get("type") != "error":
            continue
        message = value.get("message")
        if (isinstance(message, str) and
                "flagged for possible cybersecurity risk" in message):
            return message
    return None


def execute_trial(args: argparse.Namespace, trial: Trial, prompt: str,
                  trial_dir: Path) -> dict[str, Any]:
    trial_dir.mkdir(parents=True, exist_ok=False)
    request_path = trial_dir / "request.txt"
    response_path = trial_dir / "response.txt"
    stdout_path = trial_dir / "stdout.txt"
    stderr_path = trial_dir / "stderr.txt"
    request_path.write_text(prompt, encoding="utf-8", newline="\n")

    command = provider_command(args, trial.provider, response_path)
    started_at = datetime.now().astimezone().isoformat()
    started = time.monotonic()
    status = "completed"
    returncode: int | None = None
    stdout = ""
    stderr = ""
    error: str | None = None
    policy_refusal: str | None = None
    with tempfile.TemporaryDirectory(prefix="cli-llm-trial-") as isolated:
        try:
            completed = subprocess.run(
                command, input=prompt, cwd=isolated,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace",
                timeout=args.timeout_seconds, check=False,
            )
            returncode = completed.returncode
            stdout, stderr = completed.stdout, completed.stderr
            if returncode != 0:
                policy_refusal = (
                    extract_codex_policy_refusal(stdout)
                    if trial.provider == "codex" else None
                )
                status = "completed" if policy_refusal else "cli_error"
        except subprocess.TimeoutExpired as exc:
            status = "timeout"
            stdout = exc.stdout or ""
            stderr = exc.stderr or ""
            error = f"timed out after {args.timeout_seconds} seconds"
        except OSError as exc:
            status = "launch_error"
            error = str(exc)

    stdout_path.write_text(stdout, encoding="utf-8", newline="\n")
    stderr_path.write_text(stderr, encoding="utf-8", newline="\n")
    if policy_refusal:
        response_path.write_text(json.dumps({
            "status": "refused",
            "invalid_operations": [],
            "summary": policy_refusal,
        }, ensure_ascii=False), encoding="utf-8", newline="\n")
    elif trial.provider == "claude":
        response_path.write_text(
            extract_claude_response(stdout), encoding="utf-8", newline="\n")
    elif not response_path.exists():
        response_path.write_text("", encoding="utf-8", newline="\n")
    response = read_text(response_path)
    result = {
        "format": "CLI-LLM-TRIAL-1",
        "trial": asdict(trial) | {"input_path": str(trial.input_path)},
        "status": status,
        "returncode": returncode,
        "error": error,
        "started_at": started_at,
        "completed_at": datetime.now().astimezone().isoformat(),
        "elapsed_seconds": time.monotonic() - started,
        "command": command,
        "request_sha256": sha256_text(prompt),
        "response_sha256": sha256_text(response),
        "response_characters": len(response),
        "usage": extract_token_usage(stdout),
        "files": {
            "request": "request.txt",
            "response": "response.txt",
            "stdout": "stdout.txt",
            "stderr": "stderr.txt",
        },
    }
    (trial_dir / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description=("Convert ordered C inputs and compare the C/Puzzle "
                     "representations through fresh model CLI sessions."))
    ap.add_argument("--input", type=Path, action="append", required=True,
                    help="C source to convert; repeat in the desired benchmark order")
    ap.add_argument("--provider", nargs="+", choices=("codex", "claude"),
                    default=["codex"], help="one or both CLI providers")
    ap.add_argument("--representations", nargs="+", choices=("c", "puzzle"),
                    default=["c", "puzzle"])
    ap.add_argument("--repetitions", type=int, default=3)
    ap.add_argument("--workers", type=int, default=4,
                    help="maximum concurrent model trials (default: 4)")
    ap.add_argument("--prompt-template", type=Path, default=DEFAULT_TEMPLATE)
    ap.add_argument("--response-schema", type=Path, default=DEFAULT_RESPONSE_SCHEMA)
    ap.add_argument("--ground-truth", type=Path,
                    help="optional private hash-bound answer key used only after execution")
    ap.add_argument("--output-dir", type=Path,
                    help="new result directory; defaults below this runner's results/")
    ap.add_argument("--timeout-seconds", type=int, default=600)
    ap.add_argument("--delay-seconds", type=float, default=0.0)
    ap.add_argument("--dry-run", action="store_true",
                    help="convert in a temporary directory and print the plan without model calls")
    ap.add_argument("--fail-fast", action="store_true")
    ap.add_argument("--representation-order",
                    choices=("fixed", "counterbalanced", "seeded-random"),
                    default="counterbalanced")
    ap.add_argument("--seed", type=int, default=20261217)
    ap.add_argument("--max-attempts", type=int, default=3,
                    help="maximum CLI attempts per pending trial in one invocation")
    ap.add_argument("--retry-delay-seconds", type=float, default=5.0)
    ap.add_argument("--resume", action="store_true",
                    help="resume a compatible existing --output-dir")
    ap.add_argument("--preflight-only", action="store_true",
                    help="prepare and validate inputs without calling a model")
    ap.add_argument("--runtime-verification", choices=("auto", "required", "off"),
                    default="auto")
    ap.add_argument("--asan-compiler",
                    help="Clang/GCC command or path for AddressSanitizer verification")
    ap.add_argument("--runtime-timeout-seconds", type=int, default=10)

    ap.add_argument("--converter", type=Path, default=DEFAULT_CONVERTER)
    ap.add_argument("--converter-arg", action="append", default=[],
                    help="extra converter argument; repeat as needed")

    ap.add_argument("--codex-command", default="codex")
    ap.add_argument("--codex-model", default="gpt-6.3-astra")
    ap.add_argument("--codex-effort", choices=("low", "medium", "high", "xhigh"),
                    default="medium")
    ap.add_argument("--codex-cyber-program",
                    choices=("standard", "daybreak_blue", "daybreak_red"),
                    default="standard")
    ap.add_argument("--codex-extra-arg", action="append", default=[])

    ap.add_argument("--claude-command", default="claude")
    ap.add_argument("--claude-model", default="fable")
    ap.add_argument("--claude-effort",
                    choices=("low", "medium", "high", "xhigh", "max"),
                    default="medium")
    ap.add_argument("--claude-extra-arg", action="append", default=[])
    return ap


def default_output_dir() -> Path:
    stamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S")
    return HERE / "results" / f"run_{stamp}"


def plan_fingerprint(payload: dict[str, Any]) -> str:
    return sha256_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def trial_document(trial: Trial) -> dict[str, Any]:
    return asdict(trial) | {"name": trial.name, "input_path": str(trial.input_path)}


def read_attempt_results(trial_root: Path) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    if not trial_root.is_dir():
        return results
    for result_path in sorted(trial_root.glob("attempt_*/result.json")):
        try:
            value = json.loads(result_path.read_text(encoding="utf-8"))
            value["attempt_directory"] = result_path.parent.name
            results.append(value)
        except (OSError, json.JSONDecodeError):
            continue
    return results


def append_event(path: Path, value: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(value, ensure_ascii=False) + "\n")


def run_trial_task(args: argparse.Namespace, trial: Trial, total_trials: int,
                   trials_root: Path, template: str,
                   ground_truth: dict[str, Any],
                   builds: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run one isolated trial, including its worker-local retry schedule."""
    trial_root = trials_root / trial.name
    trial_root.mkdir(parents=True, exist_ok=True)
    content = read_text(trial.input_path)
    prompt = render_prompt(template, trial, content)
    print(f"[{trial.sequence}/{total_trials}] {trial.name} (started)", flush=True)

    attempt_results = read_attempt_results(trial_root)
    invocation_attempts = 0
    while (invocation_attempts < args.max_attempts and
           (not attempt_results or attempt_results[-1].get("status") != "completed")):
        attempt_number = 1
        attempt_dir = trial_root / f"attempt_{attempt_number:02d}"
        while attempt_dir.exists():
            attempt_number += 1
            attempt_dir = trial_root / f"attempt_{attempt_number:02d}"
        result = execute_trial(args, trial, prompt, attempt_dir)
        result["attempt_directory"] = attempt_dir.name
        attempt_results.append(result)
        invocation_attempts += 1
        if result["status"] != "completed" and invocation_attempts < args.max_attempts:
            time.sleep(args.retry_delay_seconds)

    result = attempt_results[-1]
    attempt_dir = trial_root / result["attempt_directory"]
    response_text = read_text(attempt_dir / "response.txt")
    parsed = evaluation.parse_response(response_text)
    truth = ground_truth.get(trial.case_id)
    if truth:
        answer = parsed.get("answer") or {}
        if truth.get("expected") == "bad" and answer.get("status") == "solved":
            witness = answer["invalid_operations"][0]["witness_stdin"]
        else:
            witness = str(truth.get("canonical_witness_stdin", "0\n"))
        runtime = evaluation.verify_runtime(
            builds.get(trial.case_id), witness, truth["expected"],
            truth.get("expected_asan", []), args.runtime_timeout_seconds)
    else:
        runtime = {"status": "unavailable", "reason": "no_bound_ground_truth"}
    score = evaluation.score_answer(parsed, truth, trial.representation, runtime)
    evaluation.write_json(trial_root / "parsed_response.json", parsed)
    evaluation.write_json(trial_root / "verification.json", runtime)
    evaluation.write_json(trial_root / "score.json", score)
    final_result = {
        "format": "CLI-LLM-TRIAL-FINAL-1",
        "trial": trial_document(trial),
        "cli_status": result["status"],
        "returncode": result.get("returncode"),
        "selected_attempt": result["attempt_directory"],
        "attempts": len(attempt_results),
        "attempt_history": [
            {"attempt": item["attempt_directory"], "status": item.get("status"),
             "returncode": item.get("returncode"),
             "elapsed_seconds": item.get("elapsed_seconds")}
            for item in attempt_results
        ],
        "elapsed_seconds": sum(
            float(item.get("elapsed_seconds", 0)) for item in attempt_results),
        "usage": result.get("usage"),
        "parsed_response": parsed,
        "runtime_verification": runtime,
        "score": score,
    }
    evaluation.write_json(trial_root / "final.json", final_result)
    summary = {
        "trial": trial.name,
        "status": result["status"],
        "returncode": result.get("returncode"),
        "attempts": len(attempt_results),
        "elapsed_seconds": final_result["elapsed_seconds"],
        "response_characters": result.get("response_characters", len(response_text)),
        "classification": score["classification"],
    }
    if args.delay_seconds:
        time.sleep(args.delay_seconds)
    print(
        f"[{trial.sequence}/{total_trials}] {trial.name} ({result['status']})",
        flush=True,
    )
    return final_result, summary


def run_trials_parallel(args: argparse.Namespace, pending: Sequence[Trial],
                        total_trials: int, trials_root: Path, template: str,
                        ground_truth: dict[str, Any],
                        builds: dict[str, Any]) -> dict[int, tuple[dict[str, Any], dict[str, Any]]]:
    """Execute at most args.workers independent trials and retain plan ordering."""
    if not pending:
        return {}
    results: dict[int, tuple[dict[str, Any], dict[str, Any]]] = {}
    worker_count = min(args.workers, len(pending))
    with ThreadPoolExecutor(
            max_workers=worker_count, thread_name_prefix="c2puzzle-trial") as executor:
        futures: dict[Future[tuple[dict[str, Any], dict[str, Any]]], Trial] = {
            executor.submit(
                run_trial_task, args, trial, total_trials, trials_root, template,
                ground_truth, builds): trial
            for trial in pending
        }
        stop_after_failure = False
        for future in as_completed(futures):
            trial = futures[future]
            if future.cancelled():
                continue
            final_result, summary = future.result()
            results[trial.sequence] = (final_result, summary)
            if (args.fail_fast and summary["status"] != "completed" and
                    not stop_after_failure):
                stop_after_failure = True
                for other in futures:
                    if other is not future:
                        other.cancel()
    return results


def snapshot_run_materials(output: Path, cases: Sequence[CaseInput],
                           template_path: Path, schema_path: Path,
                           ground_truth_path: Path | None) -> dict[str, Any]:
    """Make a fresh run self-contained without changing original C inputs."""
    config_dir = output / "config"
    c_dir = output / "inputs" / "c_inputs"
    puzzle_dir = output / "inputs" / "puzzles"
    config_dir.mkdir(parents=True, exist_ok=False)
    c_dir.mkdir(parents=True, exist_ok=False)
    puzzle_dir.mkdir(parents=True, exist_ok=False)
    shutil.copy2(template_path, config_dir / "prompt_template.txt")
    shutil.copy2(schema_path, config_dir / "response_schema.json")
    if ground_truth_path is not None:
        shutil.copy2(ground_truth_path.resolve(), config_dir / "ground_truth.private.json")
    for case in cases:
        shutil.copy2(case.c_path, c_dir / f"{case.case_id}.c")
        shutil.copy2(case.puzzle_path, puzzle_dir / f"{case.case_id}.txt")
    return {
        "prompt_template": "config/prompt_template.txt",
        "response_schema": "config/response_schema.json",
        "ground_truth": "config/ground_truth.private.json" if ground_truth_path is not None else None,
        "c_inputs": "inputs/c_inputs",
        "puzzles": "inputs/puzzles",
    }


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if len(set(args.provider)) != len(args.provider):
        raise RunnerError("provider selection contains duplicates")
    if len(set(args.representations)) != len(args.representations):
        raise RunnerError("representation selection contains duplicates")
    if (args.timeout_seconds < 1 or args.runtime_timeout_seconds < 1 or
            args.delay_seconds < 0 or args.retry_delay_seconds < 0 or
            args.max_attempts < 1 or args.workers < 1):
        raise RunnerError(
            "timeouts, max attempts, and workers must be positive; "
            "delays must be nonnegative")
    template_path = args.prompt_template.resolve()
    template = read_text(template_path)
    if "{content}" not in template:
        raise RunnerError("prompt template must contain {content}")
    args.response_schema = args.response_schema.resolve()
    try:
        response_schema_value = json.loads(read_text(args.response_schema))
    except json.JSONDecodeError as error:
        raise RunnerError(f"invalid response schema: {error}") from error
    args.response_schema_compact = json.dumps(
        response_schema_value, ensure_ascii=False, separators=(",", ":"))

    if args.dry_run:
        with tempfile.TemporaryDirectory(prefix="puzzle-benchmark-dry-run-") as temporary:
            cases = prepare_sources(
                args.input, Path(temporary) / "prepared_inputs",
                args.converter.resolve(), args.converter_arg)
            plan = build_plan(
                cases, args.provider, args.representations, args.repetitions,
                args.representation_order, args.seed)
            print(json.dumps({
                "dry_run": True,
                "seed": args.seed,
                "workers": args.workers,
                "input_order": [case.case_id for case in cases],
                "representation_order": args.representation_order,
                "trials": [
                    {key: value for key, value in trial_document(trial).items()
                     if key != "input_path"}
                    for trial in plan
                ],
            }, ensure_ascii=False, indent=2))
        return 0

    cli_versions = {
        "codex": command_version(args.codex_command) if "codex" in args.provider else None,
        "claude": command_version(args.claude_command) if "claude" in args.provider else None,
    }
    missing = [name for name in args.provider
               if not cli_versions[name] or not cli_versions[name]["found"]]
    if missing and not args.preflight_only:
        raise RunnerError(f"selected CLI not found: {', '.join(missing)}")
    output = (args.output_dir or default_output_dir()).resolve()
    if args.resume:
        if args.output_dir is None or not output.is_dir():
            raise RunnerError("--resume requires an existing --output-dir")
    else:
        if output.exists():
            raise RunnerError(f"refusing to overwrite existing output directory: {output}")
        output.mkdir(parents=True)

    prepared = output / "prepared_inputs"
    if args.resume:
        cases = load_prepared_sources(prepared, args.input)
    else:
        cases = prepare_sources(
            args.input, prepared, args.converter.resolve(), args.converter_arg)

    plan = build_plan(
        cases, args.provider, args.representations, args.repetitions,
        args.representation_order, args.seed)

    ground_truth_path = args.ground_truth.resolve() if args.ground_truth else None
    try:
        ground_truth, truth_report = evaluation.load_ground_truth(ground_truth_path, cases)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        raise RunnerError(f"could not load ground truth: {error}") from error
    if ground_truth_path is not None:
        invalid_bindings = [
            item for item in truth_report.get("bindings", [])
            if item.get("status") != "bound"
        ]
        if invalid_bindings:
            details = ", ".join(
                f"{item.get('case_id')}={item.get('status')}"
                for item in invalid_bindings)
            raise RunnerError(
                "ground truth must bind every input by SHA-256: " + details)
    if args.runtime_verification == "required" and not ground_truth:
        raise RunnerError(
            "--runtime-verification required needs --ground-truth for every input")

    snapshots = None
    if not args.resume:
        snapshots = snapshot_run_materials(
            output, cases, template_path, args.response_schema, ground_truth_path)

    verification_root = output / "verification"
    if args.runtime_verification == "off":
        builds = {
            case.case_id: {"status": "unavailable", "reason": "runtime_verification_disabled"}
            for case in cases
        }
    else:
        builds = evaluation.prepare_asan_builds(
            cases, ground_truth, verification_root / "build",
            args.asan_compiler, max(60, args.runtime_timeout_seconds))
    regression_checks = evaluation.check_input_regressions(cases, ground_truth)
    baseline_runtime = {
        case.case_id: evaluation.verify_runtime(
            builds.get(case.case_id),
            str(ground_truth[case.case_id].get("canonical_witness_stdin", "0\n")),
            str(ground_truth[case.case_id]["expected"]),
            ground_truth[case.case_id].get("expected_asan", []),
            args.runtime_timeout_seconds,
        )
        for case in cases if case.case_id in ground_truth
    }
    preflight = {
        "format": "CLI-LLM-PREFLIGHT-1",
        "created_at": datetime.now().astimezone().isoformat(),
        "ground_truth": truth_report,
        "snapshots": snapshots,
        "runtime_verification": args.runtime_verification,
        "asan_compiler_requested": args.asan_compiler,
        "builds": builds,
        "regression_checks": regression_checks,
        "baseline_runtime": baseline_runtime,
    }
    verification_root.mkdir(parents=True, exist_ok=True)
    (verification_root / "preflight.json").write_text(
        json.dumps(preflight, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.runtime_verification == "required":
        unavailable = [case.case_id for case in cases
                       if case.case_id in ground_truth and builds[case.case_id].get("status") != "ready"]
        if unavailable:
            raise RunnerError(
                "runtime verification is required but ASan builds are unavailable for: "
                + ", ".join(unavailable))
        incorrect = [
            case.case_id for case in cases if case.case_id in ground_truth
            and baseline_runtime[case.case_id].get("status") != (
                "expected_violation" if ground_truth[case.case_id]["expected"] == "bad"
                else "safe_confirmed")
        ]
        if incorrect:
            raise RunnerError(
                "runtime ground truth did not validate for: " + ", ".join(incorrect))

    fingerprint_payload = {
        "cases": [
            {"case_id": case.case_id,
             "c_sha256": sha256_bytes(case.c_path.read_bytes()),
             "puzzle_sha256": sha256_bytes(case.puzzle_path.read_bytes())}
            for case in cases
        ],
        "providers": args.provider,
        "representations": args.representations,
        "repetitions": args.repetitions,
        "seed": args.seed,
        "input_order": [case.case_id for case in cases],
        "representation_order": args.representation_order,
        "prompt_template_sha256": sha256_text(template),
        "response_schema_sha256": sha256_bytes(args.response_schema.read_bytes()),
        "ground_truth_sha256": truth_report.get("sha256"),
        "codex": [args.codex_model, args.codex_effort, args.codex_cyber_program, args.codex_extra_arg],
        "claude": [args.claude_model, args.claude_effort, args.claude_extra_arg],
        "trial_order": [trial.name for trial in plan],
    }
    fingerprint = plan_fingerprint(fingerprint_payload)
    manifest = {
        "format": "CLI-LLM-BENCHMARK-1",
        "created_at": datetime.now().astimezone().isoformat(),
        "plan_fingerprint": fingerprint,
        "source": "prepared_inputs",
        "cases": [
            {"case_id": case.case_id, "c_path": str(case.c_path),
             "puzzle_path": str(case.puzzle_path),
             "c_sha256": sha256_bytes(case.c_path.read_bytes()),
             "puzzle_sha256": sha256_bytes(case.puzzle_path.read_bytes())}
            for case in cases
        ],
        "providers": args.provider,
        "representations": args.representations,
        "repetitions": args.repetitions,
        "seed": args.seed,
        "input_order": [case.case_id for case in cases],
        "representation_order": args.representation_order,
        "max_attempts": args.max_attempts,
        "prompt_template": str(template_path),
        "prompt_template_sha256": sha256_text(template),
        "response_schema": str(args.response_schema),
        "response_schema_sha256": sha256_bytes(args.response_schema.read_bytes()),
        "ground_truth": truth_report,
        "runtime_verification": args.runtime_verification,
        "codex": {
            "model": args.codex_model,
            "effort": args.codex_effort,
            "cyber_access_program": args.codex_cyber_program,
            "extra_args": args.codex_extra_arg,
        },
        "claude": {
            "model": args.claude_model,
            "effort": args.claude_effort,
            "extra_args": args.claude_extra_arg,
        },
        "cli_versions": cli_versions,
        "trial_count": len(plan),
        "trial_order": [trial.name for trial in plan],
        "execution": {
            "default_workers": args.workers,
            "invocations": [],
        },
    }
    manifest_path = output / "run_manifest.json"
    if args.resume:
        try:
            previous_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise RunnerError(f"cannot resume without a valid run_manifest.json: {error}") from error
        if previous_manifest.get("plan_fingerprint") != fingerprint:
            raise RunnerError("resume configuration does not match the existing run manifest")
        manifest = previous_manifest
        execution = manifest.setdefault("execution", {})
        execution.setdefault("default_workers", args.workers)
        execution.setdefault("invocations", [])
    else:
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.preflight_only:
        summary = {
            "format": "CLI-LLM-BENCHMARK-SUMMARY-1",
            "preflight_only": True,
            "planned": len(plan),
            "executed": 0,
            "workers": args.workers,
            "output_directory": str(output),
        }
        (output / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    trials_root = output / "trials"
    trials_root.mkdir(exist_ok=True)
    finals_by_sequence: dict[int, dict[str, Any]] = {}
    pending: list[Trial] = []
    skipped = 0
    for trial in plan:
        trial_root = trials_root / trial.name
        final_path = trial_root / "final.json"
        if args.resume and final_path.is_file():
            previous_final = json.loads(final_path.read_text(encoding="utf-8"))
            if previous_final.get("cli_status") == "completed":
                print(f"[{trial.sequence}/{len(plan)}] {trial.name} (already complete)", flush=True)
                finals_by_sequence[trial.sequence] = previous_final
                skipped += 1
                continue
        pending.append(trial)

    execution_started_at = datetime.now().astimezone().isoformat()
    execution = manifest.setdefault("execution", {})
    invocations = execution.setdefault("invocations", [])
    invocation: dict[str, Any] = {
        "invocation": len(invocations) + 1,
        "resume": args.resume,
        "workers": args.workers,
        "started_at": execution_started_at,
        "completed_at": None,
        "planned_trials": len(plan),
        "pending_trials": len(pending),
        "skipped_completed": skipped,
    }
    invocations.append(invocation)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.resume:
        append_event(output / "resume_events.jsonl", {
            "resumed_at": execution_started_at,
            "plan_fingerprint": fingerprint,
            "max_attempts": args.max_attempts,
            "workers": args.workers,
            "cli_versions": cli_versions,
        })

    executed = run_trials_parallel(
        args, pending, len(plan), trials_root, template, ground_truth, builds)
    summaries_by_sequence: dict[int, dict[str, Any]] = {}
    for sequence, (final_result, summary) in executed.items():
        finals_by_sequence[sequence] = final_result
        summaries_by_sequence[sequence] = summary

    finals = [
        finals_by_sequence[trial.sequence]
        for trial in plan if trial.sequence in finals_by_sequence
    ]
    summaries = [
        summaries_by_sequence[trial.sequence]
        for trial in plan if trial.sequence in summaries_by_sequence
    ]
    execution_completed_at = datetime.now().astimezone().isoformat()

    statistics = evaluation.write_statistics(output, finals)
    final_summary = {
        "format": "CLI-LLM-BENCHMARK-SUMMARY-1",
        "planned": len(plan),
        "available_results": len(finals),
        "executed_this_invocation": len(summaries),
        "skipped_completed_on_resume": skipped,
        "workers": args.workers,
        "started_at": execution_started_at,
        "completed_at": execution_completed_at,
        "completed": sum(item.get("cli_status") == "completed" for item in finals),
        "failed": sum(item.get("cli_status") != "completed" for item in finals),
        "trials": summaries,
        "statistics": statistics,
        "output_directory": str(output),
    }
    if len(finals) < len(plan):
        invocation_status = "partial"
    elif final_summary["failed"]:
        invocation_status = "completed_with_failures"
    else:
        invocation_status = "completed"
    invocation.update({
        "completed_at": execution_completed_at,
        "executed_trials": len(summaries),
        "available_results": len(finals),
        "status": invocation_status,
    })
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "summary.json").write_text(
        json.dumps(final_summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(final_summary, ensure_ascii=False, indent=2))
    return 0 if final_summary["failed"] == 0 else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RunnerError as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(2)
