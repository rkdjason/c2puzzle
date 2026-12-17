# Artifacts

This directory contains only curated, versioned artifacts accompanying a paper
release. Transient historical runs and intermediate experiment outputs are not
published here.

A paper artifact should be added under a versioned subdirectory and should
include its configuration, input hashes, raw trial records, environment
metadata, analysis script, and checksums. Transient runs belong under
`evaluation/results/`, which is ignored by Git.

## Published artifacts

- [`paper-v1/four-cases-r3/`](paper-v1/four-cases-r3/README.md): pilot/test
  artifact used to validate the evaluation and publication pipeline. It is not
  the primary paper result.
- [`paper-v1/eight-cases-r10/`](paper-v1/eight-cases-r10/README.md): eight
  balanced synthetic BOF/OOB cases, ten C-only screening trials and ten Puzzle
  trials per case, frozen 8/10 selection, and AddressSanitizer-verified
  witnesses. This is the primary paper experiment.

Use `sanitize_run.py` to prepare additional runs without publishing local user,
repository, toolchain, or temporary-directory paths.
