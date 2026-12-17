# Artifacts

This directory contains only curated, versioned artifacts accompanying a paper
release. Transient historical runs and intermediate experiment outputs are not
published here.

A paper artifact should be added under a versioned subdirectory and should
include its configuration, input hashes, raw trial records, environment
metadata, analysis script, and checksums. Transient runs belong under
`evaluation/results/`, which is ignored by Git.

## Published artifacts

- [`paper-v1/four-cases-r3/`](paper-v1/four-cases-r3/README.md): protocol-bound
  C/Puzzle experiment. The currently published Codex provider run retains raw
  requests, responses, prepared inputs, provenance, aggregate tables, and
  SHA-256 checksums. Additional providers are published only after the same
  protocol and hash checks pass.

Use `sanitize_run.py` to prepare additional runs without publishing local user,
repository, toolchain, or temporary-directory paths.
