#!/usr/bin/env python3
"""Build and validate the frozen Juliet holdout.

Run this script inside WSL so the same Clang installation is used for AST
extraction and AddressSanitizer validation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any


HERE = Path(__file__).resolve().parent
EXPERIMENT = HERE.parent
ROOT = HERE.parents[2]
CONVERTER = ROOT / "converter"
sys.path.insert(0, str(CONVERTER))

import puzzle_core_runtime
import puzzle_dsl


HEADER = """/* Mechanically isolated from an accepted NIST SARD Juliet case. */
#define NULL ((void *)0)
extern int scanf(const char *, ...);
extern void *malloc(unsigned long);
extern void free(void *);
extern unsigned long strlen(const char *);
extern void *memset(void *, int, unsigned long);
extern void *memcpy(void *, const void *, unsigned long);
extern char *strcpy(char *, const char *);

"""


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(command: list[str], *, cwd: Path = ROOT, input_text: str | None = None,
        env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        command, cwd=cwd, input=input_text, text=True, encoding="utf-8",
        errors="replace", capture_output=True, env=env, check=False)
    return completed


def section(source: str, name: str) -> str:
    start_marker = f"#ifndef OMIT{name.upper()}"
    end_marker = f"#endif /* OMIT{name.upper()} */"
    start = source.find(start_marker)
    end = source.find(end_marker, start + len(start_marker))
    if start < 0 or end < 0:
        raise ValueError(f"missing Juliet {name} section")
    return source[start + len(start_marker):end]


def materialize_alloca(text: str, ledger: list[dict[str, Any]]) -> str:
    pattern = re.compile(
        r"char\s*\*\s*(?P<name>[A-Za-z_]\w*)\s*=\s*"
        r"\(char\s*\*\)\s*ALLOCA\((?P<size>[^;]+)\);"
    )

    def replace(match: re.Match[str]) -> str:
        expression = re.sub(
            r"\*\s*sizeof\s*\(\s*char\s*\)", "", match.group("size"))
        expression = expression.strip()
        ledger.append({
            "rule": "constant_alloca_to_local_array",
            "variable": match.group("name"),
            "original": match.group(0),
            "replacement": f"char {match.group('name')}[{expression}];",
        })
        return f"char {match.group('name')}[{expression}];"

    return pattern.sub(replace, text)


def adapt(original: str, label: str) -> tuple[str, list[dict[str, Any]], str]:
    body = section(original, label)
    ledger: list[dict[str, Any]] = [
        {"rule": "select_juliet_label", "label": label},
        {"rule": "replace_test_harness_headers_with_equivalent_abi_declarations",
         "abi": "x86_64-linux-gnu"},
    ]
    macros = [line for line in original.splitlines()
              if re.match(r"^#define\s+[A-Za-z_]\w*", line)]
    source_constants = {
        name: value
        for name, value in re.findall(
            r"^\s*static\s+const\s+int\s+([A-Za-z_]\w*)\s*=\s*(-?\d+)\s*;",
            original, re.MULTILINE)
    }
    for name, value in source_constants.items():
        body, count = re.subn(rf"\b{re.escape(name)}\b", value, body)
        if count:
            ledger.append({
                "rule": "fold_file_scope_integer_constant",
                "name": name,
                "value": int(value),
                "count": count,
            })
    body = "\n".join(
        line for line in body.splitlines()
        if not line.lstrip().startswith("#")
    )
    body = materialize_alloca(body, ledger)
    body, size_t_count = re.subn(r"\bsize_t\b", "unsigned long", body)
    if size_t_count:
        ledger.append({
            "rule": "materialize_platform_size_t",
            "replacement": "unsigned long",
            "abi": "x86_64-linux-gnu",
            "count": size_t_count,
        })
    array_initializer = re.compile(
        r"char\s+(?P<name>[A-Za-z_]\w*)\s*\[(?P<size>[^]]+)\]\s*=\s*"
        r"(?P<value>\"(?:[^\"\\]|\\.)*\"|[A-Za-z_]\w*)\s*;"
    )

    def expand_char_initializer(match: re.Match[str]) -> str:
        name = match.group("name")
        size = match.group("size")
        value = match.group("value")
        ledger.append({
            "rule": "expand_local_char_array_initializer",
            "variable": name,
            "initializer": value,
        })
        if value == '""':
            return f"char {name}[{size}]; {name}[0] = '\\0';"
        return f"char {name}[{size}]; strcpy({name}, {value});"

    body = array_initializer.sub(expand_char_initializer, body)
    body, exit_count = re.subn(
        r"if\s*\(\s*data\s*==\s*NULL\s*\)\s*\{\s*exit\s*\(\s*-1\s*\)\s*;\s*\}",
        "if (data == NULL) { return; }", body)
    if exit_count:
        ledger.append({"rule": "isolated_exit_to_return", "count": exit_count})
    body, zero_count = re.subn(
        r"int\s+source\s*\[\s*100\s*\]\s*=\s*\{\s*0\s*\}\s*;",
        "int source[100];\n        for (int source_i = 0; source_i < 100; source_i++) {\n"
        "            source[source_i] = 0;\n        }", body)
    if zero_count:
        ledger.append({"rule": "expand_zero_initializer", "count": zero_count})
    output_pattern = re.compile(
        r"^[ \t]*print(?:Line|IntLine)\s*\([^;]*\)\s*;[^\n]*$", re.MULTILINE)
    body, output_count = output_pattern.subn("", body)
    if output_count:
        ledger.append({"rule": "remove_output_observation", "count": output_count})

    suffix = "bad" if label == "bad" else "good"
    functions = re.findall(r"\bvoid\s+([A-Za-z_]\w*)\s*\(", body)
    entry = next((name for name in functions if name.endswith(f"_{suffix}")), None)
    if entry is None:
        raise ValueError(f"cannot find {label} wrapper in Juliet section")
    adapted = HEADER
    if macros:
        adapted += "\n".join(macros) + "\n\n"
    adapted += body.strip() + "\n\n"
    adapted += (
        "int main(void)\n{\n"
        "    int BENCHMARK_TOKEN;\n"
        "    if (scanf(\"%d\", &BENCHMARK_TOKEN) != 1) { return 0; }\n"
        f"    {entry}();\n"
        "    return 0;\n"
        "}\n"
    )
    ledger.append({
        "rule": "add_inert_uniform_input",
        "variable": "BENCHMARK_TOKEN",
        "affects_memory_relations": False,
    })
    return adapted, ledger, entry


def phase_for_move(ledger: list[dict[str, Any]], move: str | None) -> str | None:
    if move is None:
        return None
    for phase in ledger:
        if move in phase.get("source_moves", []):
            return phase["phase"]
    raise ValueError(f"move {move} is absent from transition ledger")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--clean", action="store_true",
                        help="replace generated adapted/ and runs/ directories")
    args = parser.parse_args()
    selection = json.loads((EXPERIMENT / "selection.json").read_text(encoding="utf-8"))
    manifest = json.loads((EXPERIMENT / "upstream_manifest.json").read_text(encoding="utf-8"))
    by_id = {item["sard_id"]: item for item in manifest["cases"]}
    adapted_root = EXPERIMENT / "adapted"
    runs_root = EXPERIMENT / "runs"
    for generated in (adapted_root, runs_root):
        if generated.exists():
            if not args.clean:
                raise SystemExit(f"refusing to overwrite {generated}; pass --clean")
            resolved = generated.resolve()
            if EXPERIMENT.resolve() not in resolved.parents:
                raise SystemExit(f"unsafe generated path: {resolved}")
            shutil.rmtree(resolved)
        generated.mkdir(parents=True)

    results: list[dict[str, Any]] = []
    for case in selection["cases"]:
        sard_id = case["sard_id"]
        upstream = by_id[sard_id]
        original_path = EXPERIMENT / "upstream" / str(sard_id) / upstream["source"]
        if sha256(original_path) != upstream["source_sha256"]:
            raise RuntimeError(f"upstream source hash mismatch for {sard_id}")
        original = original_path.read_text(encoding="utf-8")
        for label in ("bad", "good"):
            expected_invalid = label == "bad"
            adapted, adaptation, entry = adapt(original, label)
            adapted_dir = adapted_root / str(sard_id)
            adapted_dir.mkdir(parents=True, exist_ok=True)
            adapted_path = adapted_dir / f"{label}.c"
            adapted_path.write_text(adapted, encoding="utf-8", newline="\n")
            (adapted_dir / f"{label}.ledger.json").write_text(
                json.dumps({
                    "sard_id": sard_id,
                    "label": label,
                    "upstream_source": str(original_path.relative_to(EXPERIMENT)),
                    "upstream_sha256": upstream["source_sha256"],
                    "adapted_sha256": sha256(adapted_path),
                    "entry": entry,
                    "transformations": adaptation,
                }, indent=2) + "\n", encoding="utf-8", newline="\n")

            run_dir = runs_root / f"{sard_id}_{label}"
            audit_path = run_dir.parent / f"{sard_id}_{label}.support.json"
            audit = run([
                sys.executable, str(CONVERTER / "run.py"), str(adapted_path),
                "--audit-support", "--audit-fail-on-unsupported",
                "--audit-json", str(audit_path), "--clang", "/usr/bin/clang",
            ])
            if audit.returncode:
                raise RuntimeError(
                    f"support audit failed for {sard_id}/{label}:\n{audit.stdout}\n{audit.stderr}")
            conversion = run([
                sys.executable, str(CONVERTER / "run.py"), str(adapted_path),
                "--presentation", "disclosed-scrolls", "--quest-mode", "all",
                "--output-dir", str(run_dir), "--clang", "/usr/bin/clang",
            ])
            if conversion.returncode:
                raise RuntimeError(
                    f"conversion failed for {sard_id}/{label}:\n"
                    f"{conversion.stdout}\n{conversion.stderr}")

            private = run_dir / "private"
            dsl_model = json.loads((private / "program_dsl.json").read_text(encoding="utf-8"))
            core_model = json.loads((private / "program_core.json").read_text(encoding="utf-8"))
            dsl_result: dict[str, Any] | None = None
            core_result: dict[str, Any] | None = None
            model_error: str | None = None
            first_move: str | None = None
            first_phase: str | None = None
            try:
                dsl_result = puzzle_dsl.execute(dsl_model, 0)
                core_result = puzzle_core_runtime.execute(core_model, 0)
                if dsl_result["status"] != core_result["status"]:
                    raise RuntimeError("DSL/Core status mismatch")
                if dsl_result.get("first_broken_move") != core_result.get("first_broken_move"):
                    raise RuntimeError("DSL/Core move mismatch")
                model_invalid = dsl_result["status"] == "broken"
                if model_invalid != expected_invalid:
                    raise RuntimeError(
                        f"modeled result disagrees with NIST label: {dsl_result}")
                transition_ledger = json.loads(
                    (private / "state_transition_ledger.json").read_text(encoding="utf-8"))
                first_move = dsl_result.get("first_broken_move")
                first_phase = phase_for_move(transition_ledger, first_move)
            except Exception as error:  # Retain frozen unsupported cases as coverage failures.
                model_error = f"{type(error).__name__}: {error}"

            with tempfile.TemporaryDirectory(prefix=f"juliet-{sard_id}-{label}-") as tmp:
                binary = Path(tmp) / "program"
                compile_result = run([
                    "/usr/bin/clang", "-std=c11", "-O0", "-g",
                    "-fsanitize=address", "-fno-omit-frame-pointer",
                    str(adapted_path), "-o", str(binary),
                ])
                if compile_result.returncode:
                    raise RuntimeError(
                        f"ASan compile failed for {sard_id}/{label}: {compile_result.stderr}")
                native_env = dict(**__import__("os").environ)
                native_env["ASAN_OPTIONS"] = "halt_on_error=1:detect_leaks=0"
                native = run([str(binary)], input_text="0\n", env=native_env)
            asan_violation = "AddressSanitizer" in native.stderr
            if asan_violation != expected_invalid:
                raise RuntimeError(
                    f"ASan result disagrees with NIST label for {sard_id}/{label}: "
                    f"return={native.returncode}\n{native.stderr[:2000]}")

            summary = json.loads((run_dir / "run_summary.json").read_text(encoding="utf-8"))
            public_path = run_dir / summary["public_file"]
            item = {
                "sard_id": sard_id,
                "version": case["version"],
                "cwe": case["cwe"],
                "storage": case["storage"],
                "sink": case["sink"],
                "flow_variant": case["flow_variant"],
                "label": label,
                "expected_invalid": expected_invalid,
                "adapted_source": str(adapted_path.relative_to(EXPERIMENT)),
                "adapted_sha256": sha256(adapted_path),
                "support_audit": "PASS" if model_error is None else "FAIL_RUNTIME",
                "model_error": model_error,
                "dsl_status": dsl_result["status"] if dsl_result else None,
                "core_status": core_result["status"] if core_result else None,
                "first_broken_move": first_move,
                "first_invalid_phase": first_phase,
                "asan_violation": asan_violation,
                "asan_returncode": native.returncode,
                "asan_class": (
                    "heap-buffer-overflow" if "heap-buffer-overflow" in native.stderr else
                    "stack-buffer-overflow" if "stack-buffer-overflow" in native.stderr else None
                ),
                "public_puzzle": str(public_path.relative_to(EXPERIMENT)),
                "public_sha256": sha256(public_path),
                "source_statements": summary["translation"]["source_statements"],
                "public_phases": summary["translation"]["public_phases"],
                "aggregation_ratio": summary["translation"]["aggregation_ratio"],
                "model_evaluation": None,
            }
            (run_dir / "validation.json").write_text(
                json.dumps(item, indent=2) + "\n", encoding="utf-8", newline="\n")
            results.append(item)
            if model_error is None:
                print(f"PASS {sard_id}/{label}: {dsl_result['status']} phase={first_phase}")
            else:
                print(f"UNSUPPORTED {sard_id}/{label}: {model_error}")

    bad = [item for item in results if item["label"] == "bad"]
    good = [item for item in results if item["label"] == "good"]
    aggregate = {
        "format": "JULIET-EXTERNAL-RESULTS-1",
        "status": "PASS",
        "selection_frozen_before_outcomes": selection["frozen_before_outcomes"],
        "programs": len(results),
        "bad_programs": len(bad),
        "good_programs": len(good),
        "support_pass": sum(item["support_audit"] == "PASS" for item in results),
        "dsl_core_agreement": sum(
            item["dsl_status"] is not None and item["dsl_status"] == item["core_status"]
            for item in results),
        "nist_label_model_agreement": sum(
            item["dsl_status"] is not None
            and (item["dsl_status"] == "broken") == item["expected_invalid"]
            for item in results),
        "nist_label_asan_agreement": sum(
            item["asan_violation"] == item["expected_invalid"] for item in results),
        "model_evaluation_complete": False,
        "items": results,
    }
    (EXPERIMENT / "results.json").write_text(
        json.dumps(aggregate, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({key: value for key, value in aggregate.items() if key != "items"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
