#!/usr/bin/env python3
"""Drive IDA/Hex-Rays and freeze an unedited recursive decompilation bundle.

This module is deliberately a *gate* in front of the source converter.  It
never repairs Hex-Rays types, drops callees, or invents external-function
summaries.  Consequently a binary cannot acquire a puzzle board merely because
some hand-written C happened to resemble it: the exact pseudocode and direct
call graph that IDA emitted are retained with hashes and audited first.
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


FORMAT = "IDA-BINARY-BUNDLE-1"
SUPPORTED_SOURCE_EXTERNALS = {
    "free", "getpid", "malloc", "memcpy", "memset", "scanf", "strcpy",
    "strlen", "write",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _function_texts(manifest: dict[str, Any], evidence: Path) -> list[tuple[dict[str, Any], str]]:
    result: list[tuple[dict[str, Any], str]] = []
    for function in manifest.get("functions", []):
        relative = function.get("file")
        if not isinstance(relative, str):
            raise ValueError("IDA manifest function is missing its pseudocode file")
        path = evidence / relative
        if not path.is_file():
            raise ValueError(f"IDA pseudocode file is missing: {relative}")
        result.append((function, path.read_text(encoding="utf-8")))
    return result


def audit_hexrays_bundle(manifest: dict[str, Any], evidence: Path) -> dict[str, Any]:
    """Report deterministic blockers without modifying the pseudocode."""
    issues: list[dict[str, Any]] = []
    seen: set[tuple[str, int | None, str]] = set()

    def add(category: str, address: int | None, message: str, **detail: Any) -> None:
        key = (category, address, message)
        if key in seen:
            return
        seen.add(key)
        item: dict[str, Any] = {
            "category": category,
            "function_address": address,
            "message": message,
        }
        if detail:
            item["detail"] = detail
        issues.append(item)

    texts = _function_texts(manifest, evidence)
    defined = {item.get("name") for item, _ in texts}
    for function, text in texts:
        address = function.get("address")
        name = function.get("name", f"sub_{address:x}" if isinstance(address, int) else "unknown")
        if text.startswith("decompile failed:") or text.startswith("decompile returned None"):
            add("decompile_failure", address, f"Hex-Rays did not emit C for {name}")
        artifacts = sorted(set(re.findall(
            r"\b(?:__fastcall|__int64|__int128|_QWORD|_DWORD|_WORD|_BYTE|_OWORD|"
            r"HIBYTE|BYTE\d|LOBYTE|LODWORD)\b", text)))
        if artifacts:
            add("ida_dialect", address,
                f"{name} contains IDA-only C dialect tokens",
                tokens=artifacts)
        if re.search(r"\blong\s+double\s+a\d+", text):
            add("variadic_type_recovery", address,
                "Hex-Rays may have recovered a variadic register-save area as fixed long-double parameters")
        if re.search(r"\bgoto\s+LABEL_", text) or re.search(r"^LABEL_\d+:", text, re.MULTILINE):
            add("unsupported_control_flow", address,
                f"{name} contains decompiler goto/label control flow")
        if re.search(r"\(\s*[^)]*\*[^)]*\)\s*\([^;]*\);", text):
            add("indirect_call_or_function_pointer", address,
                f"{name} contains a function-pointer declaration or indirect call")
        globals_found = sorted(set(re.findall(
            r"\b(?:qword|dword|word|byte)_[0-9A-Fa-f]+\b|"
            r"\bprogram_invocation_short_name\b", text)))
        if globals_found:
            add("unsupported_global_state", address,
                f"{name} references binary global state", symbols=globals_found)

    for edge in manifest.get("external_edges", []):
        raw_name = edge.get("name")
        if raw_name == "indirect":
            add("unresolved_external_call", edge.get("caller"),
                "direct callee cannot be recovered at this call site",
                site=edge.get("site"))
            continue
        name = raw_name[1:] if isinstance(raw_name, str) and raw_name.startswith(".") else raw_name
        if name not in SUPPORTED_SOURCE_EXTERNALS:
            add("unsupported_external", edge.get("caller"),
                f"current Puzzle DSL has no contract for external function {name}",
                site=edge.get("site"), callee=edge.get("callee"))

    exported_addresses = {item.get("address") for item, _ in texts}
    excluded_addresses = set(manifest.get("excluded_callees", []))
    exclusions: list[dict[str, Any]] = []
    for edge in manifest.get("internal_edges", []):
        callee = edge.get("callee")
        if callee in excluded_addresses or edge.get("excluded"):
            exclusions.append({
                "caller": edge.get("caller"),
                "site": edge.get("site"),
                "callee": callee,
                "name": edge.get("name"),
                "reason": "explicitly excluded from the scoped conversion",
            })
            continue
        if callee not in exported_addresses:
            add("truncated_internal_call_graph", edge.get("caller"),
                f"internal callee {edge.get('name')} was found but not decompiled",
                site=edge.get("site"), callee=callee)

    issues.sort(key=lambda item: (
        item["function_address"] is None,
        item["function_address"] or 0,
        item["category"], item["message"]))
    for index, issue in enumerate(issues, 1):
        issue["id"] = f"Binary-Issue-{index:03d}"
    counts: dict[str, int] = {}
    for issue in issues:
        counts[issue["category"]] = counts.get(issue["category"], 0) + 1
    return {
        "format": "IDA-BINARY-SUPPORT-AUDIT-1",
        "supported": not issues,
        "board_generated": False,
        "reason": ("raw recursive Hex-Rays bundle passes the source frontend gate"
                   if not issues else
                   "raw recursive Hex-Rays bundle is outside the current exact source frontend"),
        "summary": {
            "functions": len(texts),
            "internal_edges": len(manifest.get("internal_edges", [])),
            "external_edges": len(manifest.get("external_edges", [])),
            "issues": len(issues),
            "categories": dict(sorted(counts.items())),
        },
        "defined_functions": sorted(name for name in defined if isinstance(name, str)),
        "excluded_calls": exclusions,
        "issues": issues,
    }


def freeze_bundle(binary: Path, expected_sha256: str | None, root: int,
                  depth: int, evidence: Path, output: Path,
                  ida_database: Path, ida_executable: Path,
                  exporter: Path, excluded_callees: list[int] | None = None) -> dict[str, Any]:
    actual_hash = sha256(binary)
    if expected_sha256 and actual_hash.lower() != expected_sha256.lower():
        raise ValueError(
            f"binary SHA-256 mismatch: expected {expected_sha256.lower()}, got {actual_hash}")
    if output.exists():
        raise ValueError(f"refusing to overwrite output directory: {output}")
    output.mkdir(parents=True)
    evidence.mkdir(parents=True)

    with tempfile.TemporaryDirectory(prefix="ida-binary-frontend-") as temporary:
        temporary_path = Path(temporary)
        database_copy = temporary_path / ida_database.name
        shutil.copy2(ida_database, database_copy)
        excluded_callees = sorted(set(excluded_callees or []))
        excluded_args = "".join(f" {hex(address)}" for address in excluded_callees)
        ida_switch = (
            f'-S"{exporter}" {hex(root)} {depth} "{evidence}"{excluded_args}')
        command = [str(ida_executable), "-A", ida_switch, str(database_copy)]
        completed = subprocess.run(
            command, text=True, encoding="utf-8", errors="replace",
            capture_output=True, check=False)
        (output / "ida_stdout.txt").write_text(completed.stdout, encoding="utf-8")
        (output / "ida_stderr.txt").write_text(completed.stderr, encoding="utf-8")
        if completed.returncode != 0:
            raise RuntimeError(
                f"IDA batch decompilation failed with exit code {completed.returncode}; "
                f"see {output / 'ida_stderr.txt'}")

    graph_path = evidence / "recursive_call_graph.json"
    if not graph_path.is_file():
        raise RuntimeError("IDA completed without recursive_call_graph.json")
    graph = json.loads(graph_path.read_text(encoding="utf-8"))
    if graph.get("root") != root:
        raise RuntimeError("IDA call-graph root does not match requested address")

    text_parts: list[str] = []
    files: list[dict[str, Any]] = []
    for function, text in _function_texts(graph, evidence):
        relative = function["file"]
        path = evidence / relative
        text_parts.append(
            f"/* IDA address={function['address']:#x} name={function['name']} "
            f"depth={function['depth']} */\n{text.rstrip()}\n")
        files.append({
            **function,
            "sha256": sha256(path),
        })
    bundle_path = output / "hexrays_bundle.c"
    bundle_path.write_text("\n".join(text_parts), encoding="utf-8", newline="\n")
    audit = audit_hexrays_bundle(graph, evidence)
    (output / "binary_support_audit.json").write_text(
        json.dumps(audit, indent=2) + "\n", encoding="utf-8", newline="\n")
    result = {
        "format": FORMAT,
        "binary": {
            "path": str(binary.resolve()),
            "sha256": actual_hash,
        },
        "ida": {
            "executable": str(ida_executable.resolve()),
            "database": str(ida_database.resolve()),
            "exporter": str(exporter.resolve()),
            "root": root,
            "max_internal_depth": depth,
            "excluded_callees": excluded_callees,
        },
        "call_graph": str(graph_path.resolve()),
        "functions": files,
        "hexrays_bundle": {
            "path": str(bundle_path.resolve()),
            "sha256": sha256(bundle_path),
        },
        "support_audit": "binary_support_audit.json",
        "board_generated": False,
    }
    (output / "binary_bundle_manifest.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Recursively decompile a verified binary root with IDA and audit the unedited bundle")
    parser.add_argument("binary", type=Path)
    parser.add_argument("--ida-database", type=Path, required=True)
    parser.add_argument("--ida", type=Path, required=True)
    parser.add_argument("--root", type=lambda value: int(value, 0), required=True)
    parser.add_argument("--max-depth", type=int, default=3)
    parser.add_argument(
        "--exclude-callee", type=lambda value: int(value, 0), action="append", default=[],
        help=("do not descend into this internal callee; repeatable and recorded in the "
              "manifest as a scoped-conversion exclusion"))
    parser.add_argument("--expected-sha256")
    parser.add_argument("--evidence-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument(
        "--exporter", type=Path,
        default=Path(__file__).resolve().parent / "ida_export_functions.py")
    args = parser.parse_args()
    for label, path in (("binary", args.binary), ("IDA database", args.ida_database),
                        ("IDA executable", args.ida), ("exporter", args.exporter)):
        if not path.is_file():
            raise SystemExit(f"{label} does not exist: {path}")
    try:
        result = freeze_bundle(
            args.binary.resolve(), args.expected_sha256, args.root, args.max_depth,
            args.evidence_dir.resolve(), args.output_dir.resolve(),
            args.ida_database.resolve(), args.ida.resolve(), args.exporter.resolve(),
            args.exclude_callee)
    except (ValueError, RuntimeError) as error:
        raise SystemExit(str(error)) from error
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
