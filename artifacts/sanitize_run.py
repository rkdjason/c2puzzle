#!/usr/bin/env python3
"""Create a publishable copy of an evaluation run with local paths removed."""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import re
import shutil
from typing import Any, Callable


TEXT_SUFFIXES = {".c", ".csv", ".json", ".pcir", ".pdsl", ".txt"}


def path_variants_from_string(raw: str) -> tuple[str, ...]:
    """Return native, escaped, slash, and WSL forms of one path string."""
    variants = [raw, raw.replace("\\", "/"), raw.replace("\\", "\\\\")]
    drive_match = re.match(r"^([A-Za-z]):[\\/](.*)$", raw)
    if drive_match:
        drive, suffix = drive_match.groups()
        variants.append(f"/mnt/{drive.lower()}/{suffix.replace(chr(92), '/')}")
    return tuple(dict.fromkeys(variants))


def path_variants(path: Path) -> tuple[str, ...]:
    return path_variants_from_string(str(path.resolve()))


def replace_literal(text: str, variants: tuple[str, ...], replacement: str,
                    counts: Counter[str], category: str) -> str:
    for value in sorted(variants, key=len, reverse=True):
        occurrences = text.lower().count(value.lower())
        if not occurrences:
            continue
        text = re.sub(re.escape(value), lambda _: replacement, text,
                      flags=re.IGNORECASE)
        counts[category] += occurrences
    return text


def sanitizer(repo_root: Path, user_home: Path) -> tuple[Callable[[str], str], Counter[str]]:
    counts: Counter[str] = Counter()
    repo_variants = path_variants(repo_root)
    home_variants = path_variants(user_home)
    python_patterns = (
        re.compile(r"[A-Za-z]:\\Users\\[^\\]+\\AppData\\Local\\Programs\\Python\\"
                   r"Python\d+\\python\.exe", re.IGNORECASE),
        re.compile(r"[A-Za-z]:\\\\Users\\\\[^\\]+\\\\AppData\\\\Local\\\\Programs"
                   r"\\\\Python\\\\Python\d+\\\\python\.exe", re.IGNORECASE),
    )
    temp_patterns = (
        re.compile(r"[A-Za-z]:\\Users\\[^\\]+\\AppData\\Local\\Packages\\"
                   r"[^\\]+\\AC\\#!sandbox\.\{[^}]+\}\\Temp", re.IGNORECASE),
        re.compile(r"[A-Za-z]:\\\\Users\\\\[^\\]+\\\\AppData\\\\Local\\\\Packages"
                   r"\\\\[^\\]+\\\\AC\\\\#!sandbox\.\{[^}]+\}\\\\Temp", re.IGNORECASE),
    )
    codex_patterns = (
        re.compile(r"[A-Za-z]:\\Program Files\\WindowsApps\\OpenAI\.Codex_[^\\]+\\"
                   r"app\\resources\\codex\.exe", re.IGNORECASE),
        re.compile(r"[A-Za-z]:\\\\Program Files\\\\WindowsApps\\\\OpenAI\.Codex_[^\\]+"
                   r"\\\\app\\\\resources\\\\codex\.exe", re.IGNORECASE),
    )
    clang_patterns = (
        re.compile(r"[A-Za-z]:\\Program Files\\LLVM\\bin\\clang\.exe", re.IGNORECASE),
        re.compile(r"[A-Za-z]:\\\\Program Files\\\\LLVM\\\\bin\\\\clang\.exe",
                   re.IGNORECASE),
    )

    def apply_patterns(text: str, patterns: tuple[re.Pattern[str], ...],
                       replacement: str, category: str) -> str:
        for pattern in patterns:
            text, found = pattern.subn(replacement, text)
            counts[category] += found
        return text

    def sanitize(text: str) -> str:
        text = replace_literal(text, repo_variants, "<REPO_ROOT>", counts,
                               "repository_paths")
        text = apply_patterns(text, temp_patterns, "<TEMP_ROOT>", "temporary_paths")
        text = apply_patterns(text, python_patterns, "<PYTHON>", "python_paths")
        text = apply_patterns(text, codex_patterns, "<CODEX_CLI>", "codex_paths")
        text = apply_patterns(text, clang_patterns, "<CLANG>", "clang_paths")
        text = replace_literal(text, home_variants, "<USER_HOME>", counts,
                               "remaining_user_paths")
        return text

    return sanitize, counts


def walk_strings(value: Any, sanitize: Callable[[str], str]) -> Any:
    if isinstance(value, str):
        return sanitize(value)
    if isinstance(value, list):
        return [walk_strings(item, sanitize) for item in value]
    if isinstance(value, dict):
        return {key: walk_strings(item, sanitize) for key, item in value.items()}
    return value


def rewrite_file(path: Path, sanitize: Callable[[str], str]) -> None:
    if path.suffix.lower() not in TEXT_SUFFIXES:
        return
    original = path.read_bytes()
    text = original.decode("utf-8")
    if path.suffix.lower() == ".json":
        document = json.loads(text)
        rewritten_document = walk_strings(document, sanitize)
        if rewritten_document != document:
            path.write_text(
                json.dumps(rewritten_document, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8", newline="\n",
            )
        return
    rewritten = sanitize(text)
    if rewritten != text:
        path.write_bytes(rewritten.encode("utf-8"))


def status_counts(results_csv: Path) -> dict[str, dict[str, int]]:
    result: dict[str, Counter[str]] = {}
    with results_csv.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            result.setdefault(row["representation"], Counter())[row["model_status"]] += 1
    return {name: dict(sorted(counts.items())) for name, counts in sorted(result.items())}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def omit_generated_binaries(target: Path) -> list[str]:
    """Remove reproducible ASan executables while retaining build records."""
    build_root = target / "verification" / "build"
    if not build_root.is_dir():
        return []
    omitted: list[str] = []
    for case_dir in sorted(build_root.iterdir()):
        if not case_dir.is_dir():
            continue
        for filename in ("program", "program.exe"):
            binary = case_dir / filename
            if binary.is_file():
                omitted.append(str(binary.relative_to(target)).replace("\\", "/"))
                binary.unlink()
    return omitted


def write_checksums(target: Path) -> None:
    checksums = {
        str(path.relative_to(target)).replace("\\", "/"): sha256(path)
        for path in sorted(target.rglob("*"))
        if path.is_file() and path.name != "SHA256SUMS.json"
    }
    (target / "SHA256SUMS.json").write_text(
        json.dumps({"format": "C2PUZZLE-SHA256-1", "files": checksums}, indent=2) + "\n",
        encoding="utf-8", newline="\n",
    )


def write_metadata(target: Path, counts: Counter[str], *, source_label: str,
                   published_path: str,
                   omitted_binaries: list[str]) -> None:
    manifest = json.loads((target / "run_manifest.json").read_text(encoding="utf-8"))
    statuses = status_counts(target / "results.csv")
    if len(manifest["providers"]) != 1:
        raise ValueError("a publishable provider run must contain exactly one provider")
    provider = manifest["providers"][0]
    provider_config = manifest[provider]
    model = provider_config["model"]
    effort = provider_config["effort"]
    ground_truth = manifest.get("ground_truth", {})
    ground_truth_loaded = (
        isinstance(ground_truth, dict) and ground_truth.get("status") == "loaded"
    )
    if ground_truth_loaded:
        verification_note = """Ground truth was bound to every input by SHA-256 and was not inserted into
model prompts. AddressSanitizer baseline and response-witness results are
recorded under `verification/` and each trial directory. Aggregate accuracy
fields therefore refer to this bound answer key and runtime verification.
"""
    else:
        verification_note = """Ground truth was disabled for this run. Consequently, `label_accuracy` fields
in the generated aggregate files are not accuracy measurements; the recorded
classification is `unscored_no_ground_truth`. Any post-hoc validation must be
reported separately from these raw model outcomes.
"""
    readme = f"""# {provider} provider run

This directory is a path-sanitized copy of one complete C2Puzzle evaluation
run. It contains the prepared C and puzzle inputs, converter provenance,
provider requests and responses, parsed answers, and aggregate tables.

- Created: `{manifest['created_at']}`
- Provider: `{provider}`
- Model: `{model}`
- Reasoning effort: `{effort}`
- Cases: {len(manifest['cases'])}
- Repetitions per representation: {manifest['repetitions']}
- Trials: {manifest['trial_count']}
- Observed C statuses: `{json.dumps(statuses.get('c', {}), sort_keys=True)}`
- Observed Puzzle statuses: `{json.dumps(statuses.get('puzzle', {}), sort_keys=True)}`

{verification_note}

Local paths have been replaced with `<REPO_ROOT>`, `<USER_HOME>`,
`<TEMP_ROOT>`, `<PYTHON>`, `<CLANG>`, or `<CODEX_CLI>`. The exact replacement
counts are recorded in `SANITIZATION.json`. Reproducible ASan executables are
omitted from the artifact; their build commands and runtime logs remain.
`SHA256SUMS.json` binds every published file except itself.
"""
    (target / "README.md").write_text(readme, encoding="utf-8", newline="\n")
    sanitization = {
        "format": "C2PUZZLE-SANITIZATION-1",
        "source": source_label,
        "destination": published_path,
        "scope": (
            "path normalization and omission of reproducible ASan executables; "
            "model responses and measurements unchanged"
        ),
        "replacement_counts": dict(sorted(counts.items())),
        "omitted_generated_binaries": omitted_binaries,
    }
    (target / "SANITIZATION.json").write_text(
        json.dumps(sanitization, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    write_checksums(target)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--user-home", type=Path, default=Path.home())
    parser.add_argument("--source-label")
    parser.add_argument("--published-path")
    args = parser.parse_args()

    source = args.source.resolve()
    target = args.target.resolve()
    if not source.is_dir():
        raise SystemExit(f"source run is not a directory: {source}")
    if target.exists():
        raise SystemExit(f"refusing to overwrite existing target: {target}")

    shutil.copytree(source, target)
    omitted_binaries = omit_generated_binaries(target)
    sanitize, counts = sanitizer(args.repo_root, args.user_home)
    for path in sorted(target.rglob("*")):
        if path.is_file():
            rewrite_file(path, sanitize)
    write_metadata(
        target,
        counts,
        source_label=(args.source_label or f"evaluation/results/{source.name}"),
        published_path=(args.published_path or f"artifacts/{target.name}"),
        omitted_binaries=omitted_binaries,
    )
    print(json.dumps({
        "status": "PASS",
        "files": sum(path.is_file() for path in target.rglob("*")),
        "omitted_generated_binaries": omitted_binaries,
        "replacement_counts": dict(sorted(counts.items())),
        "target": str(target),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
