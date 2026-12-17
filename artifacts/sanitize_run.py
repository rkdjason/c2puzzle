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


def path_variants(path: Path) -> tuple[str, ...]:
    raw = str(path.resolve())
    return tuple(dict.fromkeys((raw, raw.replace("\\", "/"), raw.replace("\\", "\\\\"))))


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


def write_metadata(target: Path, counts: Counter[str], *, source_label: str,
                   published_path: str) -> None:
    manifest = json.loads((target / "run_manifest.json").read_text(encoding="utf-8"))
    statuses = status_counts(target / "results.csv")
    if len(manifest["providers"]) != 1:
        raise ValueError("a publishable provider run must contain exactly one provider")
    provider = manifest["providers"][0]
    provider_config = manifest[provider]
    model = provider_config["model"]
    effort = provider_config["effort"]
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

Ground truth was disabled for this run. Consequently, `label_accuracy` fields
in the generated aggregate files are not accuracy measurements; the recorded
classification is `unscored_no_ground_truth`. Native AddressSanitizer
verification was not available in the Windows environment. Executable Puzzle
DSL and Puzzle Core checks should be reported separately from these raw model
outcomes.

Local paths have been replaced with `<REPO_ROOT>`, `<USER_HOME>`,
`<TEMP_ROOT>`, `<PYTHON>`, `<CLANG>`, or `<CODEX_CLI>`. The exact replacement
counts are recorded in `SANITIZATION.json`, and `SHA256SUMS.json` binds every
published file except itself.
"""
    (target / "README.md").write_text(readme, encoding="utf-8", newline="\n")
    sanitization = {
        "format": "C2PUZZLE-SANITIZATION-1",
        "source": source_label,
        "destination": published_path,
        "scope": "path normalization only; model responses and measurements unchanged",
        "replacement_counts": dict(sorted(counts.items())),
    }
    (target / "SANITIZATION.json").write_text(
        json.dumps(sanitization, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    checksums = {
        str(path.relative_to(target)).replace("\\", "/"): sha256(path)
        for path in sorted(target.rglob("*"))
        if path.is_file() and path.name != "SHA256SUMS.json"
    }
    (target / "SHA256SUMS.json").write_text(
        json.dumps({"format": "C2PUZZLE-SHA256-1", "files": checksums}, indent=2) + "\n",
        encoding="utf-8", newline="\n",
    )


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
    sanitize, counts = sanitizer(args.repo_root, args.user_home)
    for path in sorted(target.rglob("*")):
        if path.is_file():
            rewrite_file(path, sanitize)
    write_metadata(
        target,
        counts,
        source_label=(args.source_label or f"evaluation/results/{source.name}"),
        published_path=(args.published_path or f"artifacts/{target.name}"),
    )
    print(json.dumps({
        "status": "PASS",
        "files": sum(path.is_file() for path in target.rglob("*")),
        "replacement_counts": dict(sorted(counts.items())),
        "target": str(target),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
