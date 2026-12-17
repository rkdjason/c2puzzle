#!/usr/bin/env python3
"""Convert supported C source into Puzzle DSL/Core and a Sky-Garden game."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path, PurePosixPath
import shutil
import tempfile
import zipfile

import compiler
import ast_program_game
import puzzle_core
import puzzle_dsl
import puzzle_state_game
import support_audit


MAX_MEMBER = 10 * 1024 * 1024
MAX_ARCHIVE_TOTAL = 25 * 1024 * 1024
DEFAULT_PUBLIC_SHUFFLE_SEED = 20261217


def safe_member(name: str) -> PurePosixPath:
    path = PurePosixPath(name.replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts:
        raise ValueError(f"unsafe ZIP member: {name}")
    return path


def choose_c_member(archive: zipfile.ZipFile, requested: str | None) -> str:
    candidates = [
        info.filename for info in archive.infolist()
        if not info.is_dir() and info.filename.lower().endswith(".c")
    ]
    if requested:
        wanted = requested.replace("\\", "/")
        matches = [
            name for name in candidates
            if name.replace("\\", "/") == wanted
            or name.replace("\\", "/").endswith("/" + wanted)
        ]
        if len(matches) != 1:
            raise ValueError(
                f"--entry-source matched {len(matches)} files; candidates: {candidates}"
            )
        return matches[0]
    if len(candidates) == 1:
        return candidates[0]
    with_main = []
    for name in candidates:
        text = archive.read(name).decode("utf-8", "replace")
        if re.search(r"\bmain\s*\(", text):
            with_main.append(name)
    if len(with_main) == 1:
        return with_main[0]
    raise ValueError(
        "ZIP needs exactly one C file or one file containing main(). "
        f"Use --entry-source; candidates: {candidates}"
    )


def extract_zip(input_zip: Path, destination: Path, requested: str | None) -> Path:
    with zipfile.ZipFile(input_zip) as archive:
        infos = archive.infolist()
        total = sum(info.file_size for info in infos)
        if total > MAX_ARCHIVE_TOTAL:
            raise ValueError("ZIP uncompressed size exceeds 25 MiB")
        for info in infos:
            safe_member(info.filename)
            if info.flag_bits & 1:
                raise ValueError("encrypted ZIP members are unsupported")
            if info.file_size > MAX_MEMBER:
                raise ValueError(f"ZIP member exceeds 10 MiB: {info.filename}")
        chosen = choose_c_member(archive, requested)
        for info in infos:
            if info.is_dir():
                continue
            relative = safe_member(info.filename)
            target = destination.joinpath(*relative.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, target.open("wb") as output:
                shutil.copyfileobj(source, output)
        chosen_path = destination.joinpath(*safe_member(chosen).parts)
        if not chosen_path.is_file():
            raise ValueError("selected C file was not extracted")
        return chosen_path


def prepare_source(
    input_path: Path,
    private_dir: Path,
    entry: str | None,
    extra_sources: list[Path] | None = None,
) -> tuple[Path, dict[str, object] | None, Path | list[Path]]:
    """Freeze one source or build a deterministic single-TU source bundle.

    Defined functions from every bundle member enter the unchanged AST/DSL/Core
    pipeline.  The private manifest maps generated line ranges back to the
    supplied files; public renderers never expose these paths.
    """
    if input_path.suffix.lower() == ".zip":
        tree = private_dir / "input_tree"
        tree.mkdir(parents=True)
        selected = extract_zip(input_path, tree, entry)
        local_include = selected.parent
        entry_display = f"{input_path}!/{selected.relative_to(tree).as_posix()}"
    else:
        if input_path.suffix.lower() != ".c":
            raise ValueError("input must be a .c file or .zip archive")
        selected = private_dir / "input.c"
        selected.write_bytes(input_path.read_bytes())
        local_include = input_path.parent
        entry_display = str(input_path)

    extras = [path.resolve() for path in (extra_sources or [])]
    if not extras:
        return selected, None, local_include

    seen: set[Path] = set()
    if input_path.suffix.lower() == ".c":
        seen.add(input_path.resolve())
    for path in extras:
        if not path.is_file():
            raise ValueError(f"extra source does not exist: {path}")
        if path.suffix.lower() != ".c":
            raise ValueError(f"extra source must be a .c file: {path}")
        if path in seen:
            raise ValueError(f"duplicate source bundle member: {path}")
        seen.add(path)

    members = [(selected, "entry", entry_display)] + [
        (path, "definition", str(path)) for path in extras
    ]
    total = sum(path.stat().st_size for path, _, _ in members)
    if total > MAX_ARCHIVE_TOTAL:
        raise ValueError("combined source size exceeds 25 MiB")

    chunks: list[str] = []
    manifest_members: list[dict[str, object]] = []
    next_line = 1
    for index, (path, role, display_path) in enumerate(members, start=1):
        if path.stat().st_size > MAX_MEMBER:
            raise ValueError(f"source bundle member exceeds 10 MiB: {display_path}")
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as error:
            raise ValueError(f"source bundle member is not UTF-8: {display_path}") from error
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        if not text.endswith("\n"):
            text += "\n"
        marker = f"/* C-SOURCE-BUNDLE-1 member {index}: {role} */\n"
        chunks.extend((marker, text))
        start_line = next_line + 1
        line_count = len(text.splitlines())
        end_line = start_line + line_count - 1
        manifest_members.append({
            "index": index,
            "role": role,
            "path": display_path,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "generated_start_line": start_line,
            "generated_end_line": end_line,
        })
        next_line = end_line + 1

    bundle_path = private_dir / "input.c"
    bundle_path.write_text("".join(chunks), encoding="utf-8", newline="\n")
    manifest: dict[str, object] = {
        "format": "C-SOURCE-BUNDLE-1",
        "members": manifest_members,
        "combined_sha256": hashlib.sha256(bundle_path.read_bytes()).hexdigest(),
    }
    (private_dir / "source_bundle.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8", newline="\n")
    include_dirs: list[Path] = []
    for directory in [local_include, *(path.parent for path in extras)]:
        if directory not in include_dirs:
            include_dirs.append(directory)
    return bundle_path, manifest, include_dirs


def build_source_call_graph(model: dict[str, object]) -> dict[str, object]:
    """Record calls resolved by the complete normalized source model."""
    functions = model.get("functions", [])
    assert isinstance(functions, list)
    defined = {
        function["name"] for function in functions
        if isinstance(function, dict) and isinstance(function.get("name"), str)
    }
    calls: dict[str, set[str]] = {name: set() for name in defined}

    def visit(value: object, owner: str) -> None:
        if isinstance(value, dict):
            if value.get("kind") == "call" and isinstance(value.get("name"), str):
                calls[owner].add(value["name"])
            for child in value.values():
                visit(child, owner)
        elif isinstance(value, list):
            for child in value:
                visit(child, owner)

    for function in functions:
        if not isinstance(function, dict) or function.get("name") not in defined:
            continue
        visit(function.get("body", []), function["name"])

    internal = {
        name: sorted(target for target in targets if target in defined)
        for name, targets in calls.items()
    }
    external = {
        name: sorted(target for target in targets if target not in defined)
        for name, targets in calls.items()
    }
    if "main" in defined:
        entries = ["main"]
    else:
        called = {target for targets in internal.values() for target in targets}
        entries = sorted(defined - called) or sorted(defined)

    reachable: set[str] = set()
    pending = list(entries)
    while pending:
        name = pending.pop()
        if name in reachable:
            continue
        reachable.add(name)
        pending.extend(internal.get(name, []))

    edges = [
        {"caller": caller, "callee": callee}
        for caller in sorted(internal)
        for callee in internal[caller]
    ]
    return {
        "format": "C-SOURCE-CALL-GRAPH-1",
        "entry_functions": entries,
        "defined_functions": sorted(defined),
        "reachable_functions": sorted(reachable),
        "internal_edges": edges,
        "functions": [
            {
                "name": name,
                "reachable_from_entry": name in reachable,
                "internal_calls": internal[name],
                "external_calls": external[name],
            }
            for name in sorted(defined)
        ],
    }


def run_support_audit(args: argparse.Namespace, input_path: Path) -> int:
    """Parse once and report every statically recognizable support gap."""
    with tempfile.TemporaryDirectory(prefix="puzzle-support-audit-") as temporary:
        staging = Path(temporary) / "private"
        staging.mkdir(parents=True)
        selected, source_bundle, local_include = prepare_source(
            input_path, staging, args.entry_source, args.extra_source)
        toolchain = compiler.configure_toolchain(
            args.clang, args.include_dir, args.target, local_include)
        parsed = compiler.parse_ast_source(selected)
        source = selected.read_text(encoding="utf-8")
        audit = support_audit.audit_program(
            parsed["ast"], source, parsed["source_sha256"], parsed["inventory"])
        report = {
            "format": audit.pop("format"),
            "input_path": str(input_path),
            "extra_sources": [str(path.resolve()) for path in args.extra_source],
            "selected_source": str(selected.relative_to(staging)),
            "source_bundle": source_bundle,
            "toolchain": toolchain,
            **audit,
        }

    destination = args.audit_json
    if destination is None and args.output_dir is not None:
        output = args.output_dir.resolve()
        if output.exists() and not output.is_dir():
            raise SystemExit(f"audit output is not a directory: {output}")
        output.mkdir(parents=True, exist_ok=True)
        destination = output / "support_audit.json"
    if destination is not None:
        destination = destination.resolve()
        if destination.exists():
            raise SystemExit(f"refusing to overwrite audit report: {destination}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8", newline="\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 2 if args.audit_fail_on_unsupported and not report["supported"] else 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Render every supported source-AST statement as a neutral game program."
    )
    ap.add_argument("input", type=Path, help="C source or ZIP containing C source")
    ap.add_argument("--output-dir", type=Path,
                    help="conversion output directory; optional with --audit-support")
    ap.add_argument("--audit-support", action="store_true",
                    help="collect all unsupported AST nodes, types, shapes, and external calls")
    ap.add_argument("--audit-json", type=Path,
                    help="write --audit-support JSON to this path")
    ap.add_argument("--audit-fail-on-unsupported", action="store_true",
                    help="return exit code 2 when the audit finds unsupported constructs")
    ap.add_argument("--entry-source", help="C member to select when ZIP is ambiguous")
    ap.add_argument(
        "--extra-source", type=Path, action="append", default=[],
        help=("additional C function-definition source; repeat to combine several files "
              "into the same analysis unit without changing translation rules"),
    )
    ap.add_argument("--clang", type=Path)
    ap.add_argument("--include-dir", type=Path)
    ap.add_argument("--target", default="x86_64-unknown-linux-gnu")
    ap.add_argument("--shuffle-seed", type=int,
                    help=("override the default deterministic public-presentation shuffle "
                          "seed without changing formulas, control flow, or private provenance"))
    ap.add_argument("--no-shuffle", action="store_true",
                    help="preserve source presentation order instead of the default shuffle")
    ap.add_argument("--quest-mode", choices=("first", "all"), default="first",
                    help="ask for one first broken move or a catalogue of all distinct first-broken moves")
    ap.add_argument("--presentation", choices=("standard", "opaque", "state-transition",
                                                "disclosed-scrolls"),
                    default="standard",
                    help=("public ast-game presentation: opaque removes source identifier hints; "
                          "state-transition aggregates statements into disclosed public phases; "
                          "disclosed-scrolls uses the same phases in a named-scroll festival layout"))
    args = ap.parse_args()

    if not args.audit_support and (args.audit_json or args.audit_fail_on_unsupported):
        raise SystemExit("--audit-json and --audit-fail-on-unsupported require --audit-support")
    if args.no_shuffle and args.shuffle_seed is not None:
        raise SystemExit("--no-shuffle and --shuffle-seed cannot be used together")

    input_path = args.input.resolve()
    if not input_path.is_file():
        raise SystemExit(f"input does not exist: {input_path}")
    if args.audit_support:
        return run_support_audit(args, input_path)
    if args.output_dir is None:
        raise SystemExit("--output-dir is required unless --audit-support is used")
    output = args.output_dir.resolve()
    if output.exists():
        raise SystemExit(f"refusing to overwrite existing output directory: {output}")
    public_dir = output / "public"
    private_dir = output / "private"
    public_dir.mkdir(parents=True)
    private_dir.mkdir(parents=True)

    selected, source_bundle, local_include = prepare_source(
        input_path, private_dir, args.entry_source, args.extra_source)
    toolchain = compiler.configure_toolchain(
        args.clang, args.include_dir, args.target, local_include
    )
    parsed = compiler.parse_ast_source(selected)
    model, ledger = ast_program_game.normalize_program(
        parsed["ast"], selected.read_text(encoding="utf-8"),
        parsed["source_sha256"]
    )
    call_graph = build_source_call_graph(model)
    (private_dir / "source_call_graph.json").write_text(
        json.dumps(call_graph, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8", newline="\n")
    if source_bundle is not None:
        source_bundle["call_graph_file"] = "private/source_call_graph.json"
        (private_dir / "source_bundle.json").write_text(
            json.dumps(source_bundle, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8", newline="\n")
    (private_dir / "source_ast.json").write_text(
        json.dumps(parsed["ast"], indent=2) + "\n", encoding="utf-8"
    )
    (private_dir / "program_ast.json").write_text(
        json.dumps(model, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    dsl_model = puzzle_dsl.from_program_model(model)
    (private_dir / "program_dsl.json").write_text(
        json.dumps(dsl_model, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8"
    )
    (private_dir / "program.pdsl").write_text(
        puzzle_dsl.render_text(dsl_model), encoding="utf-8", newline="\n"
    )
    core_model = puzzle_core.lower_program(dsl_model, target=args.target)
    (private_dir / "program_core.json").write_text(
        json.dumps(core_model, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8"
    )
    (private_dir / "program.pcir").write_text(
        puzzle_core.render_text(core_model), encoding="utf-8", newline="\n"
    )
    (private_dir / "core_ledger.json").write_text(
        json.dumps(puzzle_core.operation_ledger(core_model),
                   ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8"
    )
    core_stats = puzzle_core.statistics(core_model)
    coverage = {
        "ast_inventory": parsed["inventory"],
        "translated_statements": model["coverage"]["statements"],
        "translated_statement_kinds": model["coverage"]["statement_kinds"],
        "source_functions": model["coverage"]["source_functions"],
        "source_records": model["coverage"]["source_records"],
        "core_ir": core_stats,
        "unsupported_nodes": model["coverage"]["unsupported_nodes"],
        "paths_searched": 0,
        "slices_computed": 0,
        "suspicious_accesses_selected": 0,
        "safety_predicates_generated": 0,
        "whole_program_equivalence_ready": False,
        "reason": ("all supported source statements are translated without a vulnerability property; "
                   "libc, compiler lowering and native-binary correspondence remain unproved"),
    }
    (private_dir / "coverage.json").write_text(
        json.dumps(coverage, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    board = public_dir / "complete_rulebook.txt"
    effective_shuffle_seed = (
        None if args.no_shuffle
        else (args.shuffle_seed
              if args.shuffle_seed is not None
              else DEFAULT_PUBLIC_SHUFFLE_SEED)
    )
    if args.presentation in {"state-transition", "disclosed-scrolls"}:
        (private_dir / "statement_ledger.json").write_text(
            json.dumps(ledger, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8", newline="\n")
        result = puzzle_state_game.generate(
            dsl_model, board, private_dir / "state_transition_ledger.json",
            quest_mode=args.quest_mode,
            style=("disclosed-scrolls" if args.presentation == "disclosed-scrolls"
                   else "atlas"),
            layout=("source" if args.no_shuffle else "shuffled"),
            layout_seed=effective_shuffle_seed,
        )
    else:
        result = ast_program_game.generate(
            dsl_model, board, private_dir / "statement_ledger.json",
            shuffle_seed=effective_shuffle_seed, ledger=ledger,
            quest_mode=args.quest_mode, presentation=args.presentation
        )
    whole_ready = False
    summary = {
        "status": "PASS", "format": "ast-game",
        "input_path": str(input_path),
        "extra_sources": [str(path.resolve()) for path in args.extra_source],
        "selected_source": str(selected.relative_to(output)),
        "source_bundle": source_bundle,
        "source_sha256": hashlib.sha256(selected.read_bytes()).hexdigest(),
        "toolchain": toolchain, "public_file": str(board.relative_to(output)),
        "translation": result,
        "call_graph": ({
            "file": "private/source_call_graph.json",
            "entry_functions": call_graph["entry_functions"],
            "defined_functions": len(call_graph["defined_functions"]),
            "reachable_functions": len(call_graph["reachable_functions"]),
            "internal_edges": len(call_graph["internal_edges"]),
        } if call_graph is not None else None),
        "core_ir": core_stats,
        "whole_C_or_ELF_equivalence_ready": whole_ready,
    }
    (output / "run_summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({"status": "PASS", "public_file": str(board), **result}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
