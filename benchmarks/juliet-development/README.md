# Juliet development selection

This directory contains the Juliet-derived C inputs used to exercise supported
stack and heap buffer-overflow patterns during development.

- `SELECTION_PROTOCOL.md` defines the population and fixed strata.
- `selection.json` records the selected SARD identifiers.
- `upstream_manifest.json` records upstream locations and SHA-256 digests.
- `adapted/` contains the exact C inputs and mechanical modification ledgers.
- `tools/build_benchmark.py` reproduces adaptation and validation after the
  corresponding upstream files are placed under `upstream/`.

Generated `runs/`, sanitizer records, and result summaries are ignored by Git.
This corpus is not the confirmatory holdout.
