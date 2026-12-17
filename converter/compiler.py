#!/usr/bin/env python3
"""Whole-source, fail-closed inventory of native Clang O0 LLVM IR.

The only substantive input is a C file.  No bug class, line, marker or witness
is accepted.  The output is an internal transition inventory, *not* a public
equivalent puzzle: unknown libc, environment and C/ELF obligations remain.
"""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any


TARGET = os.environ.get("RELAY_TARGET", "x86_64-unknown-linux-gnu")
CLANG: Path | None = None
INCLUDE: Path | None = None
LOCAL_INCLUDES: list[Path] = []


def _unity_candidates() -> list[tuple[Path, Path]]:
    if os.name != "nt":
        return []
    root = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Unity" / "Hub" / "Editor"
    candidates = []
    if root.is_dir():
        for editor in sorted(root.iterdir(), reverse=True):
            em = (
                editor / "Editor" / "Data" / "PlaybackEngines" / "WebGLSupport"
                / "BuildTools" / "Emscripten"
            )
            clang = em / "llvm" / "clang.exe"
            include = em / "emscripten" / "cache" / "sysroot" / "include"
            if clang.is_file() and include.is_dir():
                candidates.append((clang, include))
    return candidates


def configure_toolchain(
    clang: str | Path | None = None,
    include: str | Path | None = None,
    target: str | None = None,
    local_include: str | Path | list[str | Path] | tuple[str | Path, ...] | None = None,
) -> dict[str, Any]:
    global CLANG, INCLUDE, LOCAL_INCLUDES, TARGET
    if target:
        TARGET = target
    explicit_clang = clang or os.environ.get("RELAY_CLANG")
    explicit_include = include or os.environ.get("RELAY_INCLUDE")
    if explicit_clang:
        CLANG = Path(explicit_clang).expanduser().resolve()
    else:
        on_path = shutil.which("clang") or shutil.which("clang.exe")
        if on_path:
            CLANG = Path(on_path).resolve()
        else:
            unity = _unity_candidates()
            if unity:
                CLANG, unity_include = unity[0]
                if not explicit_include:
                    explicit_include = unity_include
    INCLUDE = (
        Path(explicit_include).expanduser().resolve()
        if explicit_include else None
    )
    raw_local_includes = (
        list(local_include)
        if isinstance(local_include, (list, tuple))
        else ([local_include] if local_include else [])
    )
    LOCAL_INCLUDES = []
    for raw in raw_local_includes:
        resolved = Path(raw).expanduser().resolve()
        if resolved not in LOCAL_INCLUDES:
            LOCAL_INCLUDES.append(resolved)
    if CLANG is None or not CLANG.is_file():
        raise RuntimeError(
            "Clang was not found. Install clang, add it to PATH, or pass --clang."
        )
    if INCLUDE is not None and not INCLUDE.is_dir():
        raise RuntimeError(f"include directory does not exist: {INCLUDE}")
    for local in LOCAL_INCLUDES:
        if not local.is_dir():
            raise RuntimeError(f"local include directory does not exist: {local}")
    result: dict[str, Any] = {
        "clang": str(CLANG),
        "include": str(INCLUDE) if INCLUDE else None,
        "local_include": str(LOCAL_INCLUDES[0]) if LOCAL_INCLUDES else None,
        "target": TARGET,
    }
    if len(LOCAL_INCLUDES) > 1:
        result["local_includes"] = [str(path) for path in LOCAL_INCLUDES]
    return result

CORE = {
    "alloca", "load", "store", "getelementptr", "icmp", "add", "sub",
    "mul", "sext", "zext", "trunc", "phi", "br", "switch", "ret",
    "and", "or", "xor", "select", "ashr", "lshr", "shl",
}
ASSUMED_EXTERNAL = {
    "scanf": "E_SCAN_SUCCESS_INT: each reached %d stores one selected signed i32; physical stdin and buffering are not certified",
    "printf": "E_PRINTF: formatted output succeeds and has no relevant memory writes; variadic arguments are still evaluated",
    "setvbuf": "E_SETVBUF: returns success and changes no modeled memory; exact libc stream effects remain unknown",
    "open": "E_OPEN: a fresh nonnegative descriptor is returned; filesystem and failure behavior remain unmodeled",
    "malloc": "H_MALLOC: requested-size byte object or null chosen per reached call; new bytes are indeterminate",
    "calloc": "H_CALLOC: requested-product byte object or null chosen per reached call; new bytes are zero-initialized",
    "free": "H_FREE: valid heap-base release only; allocator reuse/concurrency remain unmodeled",
    "read": "E_READ: POSIX-like byte/count choices require a shared fd0/stdio contract not yet implemented",
    "close": "E_CLOSE: descriptor state requires an environment contract",
    "write": "E_WRITE: descriptor and byte effects require an environment contract",
    "usleep": "E_SLEEP: timing/signal behavior requires an environment contract",
    "vsnprintf": "E_VSNPRINTF: formatting and va_list effects require a libc contract",
    "strlen": "E_STRLEN: scans initialized NUL-terminated bytes; unknown otherwise",
    "llvm.va_start": "C_VA_START: vararg ABI state is not implemented",
    "llvm.va_end": "C_VA_END: vararg ABI state is not implemented",
}


def clang_output(source: bytes, flags: list[str]) -> str:
    if CLANG is None:
        configure_toolchain()
    assert CLANG is not None
    cmd = [str(CLANG), "-target", TARGET]
    if INCLUDE is not None:
        cmd += ["-isystem", str(INCLUDE)]
    for local in LOCAL_INCLUDES:
        cmd += ["-iquote", str(local)]
    cmd += ["-x", "c", "-std=gnu11", *flags, "-"]
    try:
        p = subprocess.run(cmd, input=source, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=90, check=False)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("native Clang timed out") from exc
    if p.returncode:
        raise RuntimeError(p.stderr.decode("utf-8", "replace")[:1200])
    return p.stdout.decode("utf-8", "replace")


def split_top(text: str, delimiter: str = ",") -> list[str]:
    """Split a type/operand list without breaking nested LLVM aggregates."""
    result: list[str] = []
    start = 0
    stack: list[str] = []
    quote = False
    escaped = False
    ends = {"(": ")", "[": "]", "{": "}", "<": ">"}
    for i, ch in enumerate(text):
        if quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                quote = False
            continue
        if ch == '"':
            quote = True
        elif ch in ends:
            stack.append(ends[ch])
        elif stack and ch == stack[-1]:
            stack.pop()
        elif ch == delimiter and not stack:
            result.append(text[start:i].strip())
            start = i + 1
    result.append(text[start:].strip())
    return result


def _strip_metadata(text: str) -> str:
    return re.sub(r",\s*!(?:dbg|llvm\.loop|tbaa|range|prof)\s*!\d+.*$", "", text)


def _parse_ir(ir: str) -> dict[str, Any]:
    lines = ir.replace("\r", "").splitlines()
    debug_lines = {m.group(1): int(m.group(2)) for x in lines
                   if (m := re.match(r"!(\d+)\s*=\s*!DILocation\(line:\s*(\d+)", x))}
    structs: dict[str, str] = {}
    globals_: dict[str, dict[str, Any]] = {}
    functions: dict[str, dict[str, Any]] = {}
    declarations: dict[str, str] = {}
    current: dict[str, Any] | None = None
    block: dict[str, Any] | None = None
    pending_switch: str | None = None
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if current is None:
            if (m := re.match(r"(%[\w.]+)\s*=\s*type\s+(.+)$", line)):
                structs[m.group(1)] = m.group(2)
            elif (m := re.match(r"@([\w.]+)\s*=\s*(.+)$", line)):
                name, tail = m.groups()
                if " global " in " " + tail or " constant " in " " + tail:
                    globals_[name] = {"name": name, "declaration": tail,
                                      "external": tail.startswith("external ")}
            elif (m := re.match(r"declare\s+.+?@([\w.]+)\s*\(", line)):
                declarations[m.group(1)] = line
            elif (m := re.match(r"define\s+.+?@([\w.]+)\((.*)\).*\{$", line)):
                name = m.group(1)
                args = m.group(2)
                current = {"name": name, "signature": line,
                           "args": args, "blocks": []}
                functions[name] = current
                # Numeric LLVM SSA argument names reserve the first N slots;
                # the implicit entry label is the next slot, even though no
                # label is printed before the first instruction.
                numeric_args = [int(x) for x in re.findall(r"%(\d+)(?:,|$)", args)]
                entry_id = str(max(numeric_args) + 1) if numeric_args else "0"
                block = {"id": entry_id, "instructions": []}
                current["blocks"].append(block)
            continue
        if line == "}":
            current = None
            block = None
            pending_switch = None
            continue
        if (m := re.match(r"([\w.]+):\s*(?:;.*)?$", line)):
            block = {"id": m.group(1), "instructions": []}
            current["blocks"].append(block)
            continue
        if line.startswith(";"):
            continue
        if pending_switch is not None:
            assert block is not None
            block["instructions"][-1]["raw"] += " " + line
            if line.startswith("]"):
                pending_switch = None
            continue
        if block is None:
            raise RuntimeError("instruction outside a basic block")
        dbg = re.search(r"!dbg\s+!(\d+)", line)
        dest = None
        instruction = _strip_metadata(line)
        if (m := re.match(r"(%[\w.]+)\s*=\s*(.+)$", instruction)):
            dest, instruction = m.groups()
        op_match = re.match(r"([a-z]+)\b", instruction)
        opcode = op_match.group(1) if op_match else "UNKNOWN_SYNTAX"
        call = None
        if opcode == "call":
            c = re.search(r"@([\w.]+)\s*\(", instruction)
            call = c.group(1) if c else None
        if opcode in CORE:
            status = "CORE_DISPATCH_RUNTIME_GATED"
        elif opcode == "call" and call == "llvm.dbg.declare":
            status = "DEBUG_NO_EFFECT"
        elif opcode == "call" and call in functions:
            status = "INTERNAL_CALL"
        elif opcode == "call" and call in ASSUMED_EXTERNAL:
            status = "EXTERNAL_OBLIGATION"
        elif opcode == "call":
            status = "UNKNOWN_CALL"
        else:
            status = "UNKNOWN_OPCODE"
        node = {"dest": dest, "opcode": opcode, "raw": instruction,
                "line": debug_lines.get(dbg.group(1)) if dbg else None,
                "callee": call, "status": status}
        block["instructions"].append(node)
        if opcode == "switch" and not instruction.rstrip().endswith("]"):
            pending_switch = instruction

    # Calls can precede later definitions.  Reclassify after the whole module
    # has been seen, and reject any indirect call conservatively.
    for fn in functions.values():
        for bb in fn["blocks"]:
            for ins in bb["instructions"]:
                if ins["opcode"] == "call":
                    name = ins["callee"]
                    if name in functions:
                        ins["status"] = "INTERNAL_CALL"
                    elif name == "llvm.dbg.declare":
                        ins["status"] = "DEBUG_NO_EFFECT"
                    elif name in ASSUMED_EXTERNAL:
                        ins["status"] = "EXTERNAL_OBLIGATION"
                    else:
                        ins["status"] = "UNKNOWN_CALL"
    return {"target": TARGET, "structs": structs, "globals": globals_,
            "functions": functions, "declarations": declarations}


def _ast_inventory(ast: dict[str, Any], source_line_count: int) -> dict[str, Any]:
    """Count all source-owned operational AST nodes, not included headers."""
    defs: list[dict[str, Any]] = []
    globals_: list[dict[str, Any]] = []
    for node in ast.get("inner", []):
        loc = node.get("loc", {})
        # stdin-owned nodes have a direct source offset and no header file or
        # includedFrom chain.  Header decls can coincidentally share a line.
        if loc.get("file") or loc.get("includedFrom"):
            continue
        line = loc.get("line")
        if not isinstance(line, int) or not 1 <= line <= source_line_count:
            continue
        kind = node.get("kind")
        if kind == "FunctionDecl" and any(x.get("kind") == "CompoundStmt"
                                             for x in node.get("inner", [])):
            defs.append(node)
        elif kind == "VarDecl" and node.get("isUsed"):
            globals_.append(node)
    kinds: Counter[str] = Counter()
    lines: dict[str, list[int]] = {}
    for fn in defs:
        stack = [fn]
        while stack:
            node = stack.pop()
            kind = node.get("kind", "UNKNOWN_AST")
            if kind.endswith(("Expr", "Stmt", "Operator")) or kind in {"CallExpr", "ArraySubscriptExpr"}:
                kinds[kind] += 1
                line = node.get("range", {}).get("begin", {}).get("line") or node.get("loc", {}).get("line")
                if isinstance(line, int):
                    lines.setdefault(kind, []).append(line)
            stack.extend(reversed(node.get("inner", [])))
    return {"functions": [n.get("name") for n in defs],
            "globals": [n.get("name") for n in globals_],
            "operation_kinds": dict(sorted(kinds.items())),
            "operation_lines": {k: sorted(set(v)) for k, v in lines.items()}}


def parse_ast_source(source_path: Path) -> dict[str, Any]:
    """Parse C directly to Clang's JSON AST without producing LLVM IR.

    The returned object is intentionally separate from ``compile_source`` so
    callers can demonstrate that the AST-constraint format has no LLVM stage.
    """
    source = source_path.read_bytes()
    ast = json.loads(clang_output(
        source, ["-Xclang", "-ast-dump=json", "-fsyntax-only"]
    ))
    return {
        "ast": ast,
        "source_sha256": hashlib.sha256(source).hexdigest(),
        "inventory": _ast_inventory(ast, len(source.splitlines())),
    }


def compile_source(source_path: Path) -> dict[str, Any]:
    source = source_path.read_bytes()
    ir = clang_output(source, ["-O0", "-S", "-emit-llvm", "-g", "-o", "-"])
    parsed_ast = parse_ast_source(source_path)
    ast = parsed_ast["ast"]
    module = _parse_ir(ir)
    ast_inventory = parsed_ast["inventory"]
    counts: Counter[str] = Counter()
    statuses: Counter[str] = Counter()
    callees: Counter[str] = Counter()
    unknown: list[dict[str, Any]] = []
    for fn in module["functions"].values():
        for bb in fn["blocks"]:
            for ins in bb["instructions"]:
                counts[ins["opcode"]] += 1
                statuses[ins["status"]] += 1
                if ins["callee"]:
                    callees[ins["callee"]] += 1
                if ins["status"].startswith("UNKNOWN"):
                    unknown.append({"function": fn["name"], "block": bb["id"],
                                    "line": ins["line"], "raw": ins["raw"],
                                    "status": ins["status"]})
    module["source_sha256"] = hashlib.sha256(source).hexdigest()
    module["ast_inventory"] = ast_inventory
    module["coverage"] = {
        "functions": len(module["functions"]),
        "globals": len([g for g in module["globals"].values() if not g["external"] and not g["name"].startswith(".str")]),
        "function_names": list(module["functions"]),
        "ir_instruction_count": sum(counts.values()),
        "opcode_counts": dict(sorted(counts.items())),
        "translation_status_counts": dict(sorted(statuses.items())),
        "callee_counts": dict(sorted(callees.items())),
        "unknown_instructions": unknown,
        "external_obligations": {name: ASSUMED_EXTERNAL[name] for name in sorted(callees) if name in ASSUMED_EXTERNAL},
        "whole_program_equivalence_ready": False,
        "reason": "external semantics, abstract environment, uninitialized values, and source/ELF correspondence unproved",
    }
    return module


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("source", type=Path)
    p.add_argument("--output-dir", type=Path, required=True)
    p.add_argument("--clang", type=Path)
    p.add_argument("--include-dir", type=Path)
    p.add_argument("--local-include", type=Path)
    p.add_argument("--target", default=TARGET)
    a = p.parse_args()
    configure_toolchain(a.clang, a.include_dir, a.target, a.local_include)
    a.output_dir.mkdir(parents=True, exist_ok=True)
    for name in ("transitions.json", "coverage.json"):
        if (a.output_dir / name).exists():
            raise SystemExit(f"refusing to overwrite {name}")
    module = compile_source(a.source)
    (a.output_dir / "transitions.json").write_text(json.dumps(module, indent=2), encoding="utf-8", newline="\n")
    (a.output_dir / "coverage.json").write_text(json.dumps(module["coverage"], indent=2), encoding="utf-8", newline="\n")
    print(json.dumps({k: module["coverage"][k] for k in ("functions", "globals", "ir_instruction_count", "opcode_counts", "translation_status_counts", "whole_program_equivalence_ready")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
