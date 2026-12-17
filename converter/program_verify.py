#!/usr/bin/env python3
"""Replay one solver-proposed input against the original program.

The complete-AST converter does not generate a safety predicate.  Therefore
this verifier intentionally performs no formula-level vulnerability analysis:
it compiles the frozen source with AddressSanitizer and reports what happened.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import compiler


def runtime_check(source: Path, witness: int | str, *, clang: Path | None,
                  include_dir: Path | None, target: str) -> dict:
    """Compile the frozen source with ASan and replay one submitted input."""
    toolchain = compiler.configure_toolchain(
        clang, include_dir, target, source.parent
    )
    assert compiler.CLANG is not None
    with tempfile.TemporaryDirectory(prefix="program-verify-") as temporary:
        binary = Path(temporary) / ("program.exe" if os.name == "nt" else "program")
        command = [str(compiler.CLANG), "-target", compiler.TARGET,
                   "-std=gnu11", "-O0", "-g", "-fsanitize=address"]
        if compiler.INCLUDE is not None:
            command += ["-isystem", str(compiler.INCLUDE)]
        command += [str(source), "-o", str(binary)]
        build = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               timeout=90, check=False)
        if build.returncode:
            return {"available": False, "toolchain": toolchain,
                    "build_returncode": build.returncode,
                    "build_stderr": build.stderr.decode("utf-8", "replace")[:2000]}
        env = dict(os.environ)
        env["ASAN_OPTIONS"] = "halt_on_error=1:abort_on_error=1:detect_leaks=0"
        run = subprocess.run([str(binary)], input=f"{witness}\n".encode("utf-8"),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             env=env, timeout=30, check=False)
        stderr = run.stderr.decode("utf-8", "replace")
        sanitizer = ("AddressSanitizer" in stderr and
                     any(marker in stderr for marker in (
                         "buffer-overflow", "use-after-free", "double-free",
                         "stack-use-after", "global-buffer-overflow")))
        return {"available": True, "toolchain": toolchain,
                "returncode": run.returncode,
                "sanitizer_violation": sanitizer,
                "sanitizer_class": next((x for x in (
                    "heap-buffer-overflow", "stack-buffer-overflow",
                    "global-buffer-overflow", "heap-use-after-free",
                    "double-free") if x in stderr), None),
                "stdout": run.stdout.decode("utf-8", "replace")[:1000],
                "stderr_excerpt": stderr[:3000]}


def input_kind(model: dict) -> str:
    """Infer the single supported scanf conversion from the normalized tree."""
    conversions: set[str] = set()

    def visit(value: object) -> None:
        if isinstance(value, dict):
            if value.get("kind") == "call" and value.get("name") == "scanf":
                arguments = value.get("arguments", [])
                if arguments and arguments[0].get("kind") == "text":
                    format_text = arguments[0].get("value", "")
                    if (len(format_text) >= 2
                            and format_text[0] == format_text[-1] == '"'):
                        try:
                            format_text = json.loads(format_text)
                        except json.JSONDecodeError:
                            format_text = format_text[1:-1]
                    match = re.fullmatch(r"\s*%(\d*)([ds])\s*", format_text)
                    if match is None or (match.group(1) and int(match.group(1)) <= 0):
                        raise SystemExit(f"unsupported scanf input format: {format_text!r}")
                    conversions.add(match.group(2))
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(model.get("functions", []))
    if conversions == {"s"}:
        return "text"
    if conversions == {"d"}:
        return "int"
    raise SystemExit(f"cannot infer one supported input kind from scanf: {sorted(conversions)}")


def observed_source_lines(stderr: str) -> list[int]:
    return sorted({int(value) for value in re.findall(r"input\.c:(\d+):\d+", stderr)})


def verify_catalogue(run_dir: Path, answers_path: Path, *, clang: Path | None,
                     include_dir: Path | None, target: str) -> tuple[dict, int]:
    """Replay a multi-finding answer file; completeness is deliberately not inferred."""
    summary = json.loads((run_dir / "run_summary.json").read_text(encoding="utf-8"))
    model = json.loads((run_dir / "private/program_ast.json").read_text(encoding="utf-8"))
    ledger = json.loads(
        (run_dir / "private/statement_ledger.json").read_text(encoding="utf-8"))
    answers = json.loads(answers_path.read_text(encoding="utf-8"))
    source = run_dir / summary["selected_source"]
    moves = {item["public_id"]: item for item in ledger}
    findings = answers.get("findings")
    if not isinstance(findings, list):
        raise SystemExit("answers JSON needs a findings array")

    seen: set[str] = set()
    results = []
    for index, finding in enumerate(findings, 1):
        move = finding.get("broken_move")
        witness = finding.get("emerald_count")
        errors = []
        if not isinstance(move, str) or move not in moves:
            errors.append("unknown broken_move")
        if move in seen:
            errors.append("duplicate broken_move")
        if not isinstance(witness, int) or not -(2 ** 31) <= witness < 2 ** 31:
            errors.append("emerald_count is outside the supported integer range")
        runtime = None
        lines: list[int] = []
        if not errors:
            seen.add(move)
            runtime = runtime_check(
                source, witness, clang=clang, include_dir=include_dir, target=target)
            lines = observed_source_lines(runtime.get("stderr_excerpt", ""))
            if not runtime.get("sanitizer_violation"):
                errors.append("submitted input did not trigger a sanitizer violation")
            claimed_line = moves[move].get("line")
            if claimed_line not in lines:
                errors.append("sanitizer location does not match the claimed Move")
        results.append({
            "finding_index": index,
            "broken_move": move,
            "emerald_count": witness,
            "claimed_source_line": moves.get(move, {}).get("line"),
            "observed_source_lines": lines,
            "runtime_verification": runtime,
            "accepted": not errors,
            "errors": errors,
        })

    output = {
        "format": model["format"],
        "quest_mode": summary["translation"].get("quest_mode"),
        "converter_precomputed_findings": None,
        "converter_analysis": model["analysis"],
        "submitted_findings": len(findings),
        "unique_claimed_moves": len(seen),
        "accepted_findings": sum(item["accepted"] for item in results),
        "catalogue_completeness_certified": False,
        "results": results,
    }
    return output, (0 if all(item["accepted"] for item in results) else 1)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Execute one solver-proposed input on the frozen source."
    )
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("witness", nargs="?",
                        help="integer or whitespace-free text proposed by the solver")
    parser.add_argument("--answers", type=Path,
                        help="multi-finding JSON with emerald_count and broken_move entries")
    parser.add_argument("--input-kind", choices=("auto", "int", "text"), default="auto")
    parser.add_argument("--clang", type=Path)
    parser.add_argument("--include-dir", type=Path)
    parser.add_argument("--target", default=compiler.TARGET)
    parser.add_argument("--json-output", type=Path)
    args = parser.parse_args()

    if (args.witness is None) == (args.answers is None):
        raise SystemExit("provide either one witness or --answers, but not both")

    run_dir = args.run_dir.resolve()
    model_path = run_dir / "private" / "program_ast.json"
    summary_path = run_dir / "run_summary.json"
    if not model_path.is_file() or not summary_path.is_file():
        raise SystemExit("run directory does not contain a complete AST game")
    model = json.loads(model_path.read_text(encoding="utf-8"))
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    if args.answers is not None:
        result, returncode = verify_catalogue(
            run_dir, args.answers.resolve(), clang=args.clang,
            include_dir=args.include_dir, target=args.target)
        rendered = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        if args.json_output:
            args.json_output.write_text(rendered, encoding="utf-8", newline="\n")
        sys.stdout.write(rendered)
        return returncode

    kind = input_kind(model) if args.input_kind == "auto" else args.input_kind
    if kind == "int":
        try:
            submitted_input: int | str = int(args.witness)
        except ValueError as error:
            raise SystemExit("input is not a decimal integer") from error
        if not -(2 ** 31) <= submitted_input < 2 ** 31:
            raise SystemExit("input is outside the signed 32-bit range")
    else:
        submitted_input = args.witness
        if (not submitted_input or not submitted_input.isascii()
                or any(character.isspace() for character in submitted_input)):
            raise SystemExit("text input must be one nonempty whitespace-free ASCII token")
        if "\x00" in submitted_input:
            raise SystemExit("text input cannot contain a NUL character")
        if len(submitted_input) > 4096:
            raise SystemExit("text input exceeds 4096 ASCII bytes")
    source = run_dir / summary["selected_source"]
    runtime = runtime_check(source, submitted_input, clang=args.clang,
                            include_dir=args.include_dir, target=args.target)
    result = {
        "format": model["format"],
        "submitted_input": submitted_input,
        "input_kind": kind,
        "converter_precomputed_verdict": None,
        "converter_analysis": model["analysis"],
        "runtime_verification": runtime,
        "observed_invalid_memory_action": (
            bool(runtime.get("sanitizer_violation")) if runtime.get("available") else None
        ),
    }
    rendered = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.json_output:
        args.json_output.write_text(rendered, encoding="utf-8", newline="\n")
    sys.stdout.write(rendered)
    return 0 if runtime.get("available") else 2


if __name__ == "__main__":
    raise SystemExit(main())
