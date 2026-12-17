# Benchmark inputs

This directory contains source inputs and provenance needed to regenerate
experiments. Generated puzzles, binaries, sanitizer logs, provider responses,
and aggregate result files are intentionally excluded from the source release.

## Contents

- `synthetic/`: small, purpose-built programs that exercise individual
  supported language and memory-model features.
- `juliet-development/`: selected Juliet-derived cases used while developing
  the supported transformation subset.
- `juliet-holdout/`: a disjoint, frozen confirmatory selection.

Each Juliet directory includes adapted C files, a per-file modification ledger,
the selection protocol, and a manifest binding the material to its upstream
NIST SARD source. The adapted inputs are derived works; see
[`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md).

To regenerate conversion and evaluation outputs, pass individual `.c` files to
`converter/run.py` or `run_evaluation.py`. Place resulting paper artifacts in a
versioned subdirectory of `artifacts/` rather than modifying these inputs.
