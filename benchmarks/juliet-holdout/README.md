# Juliet confirmatory holdout

This directory contains the frozen Juliet-derived holdout described in
`SELECTION_PROTOCOL.md`. It is disjoint from `../juliet-development/`.

- `selection.json` records the frozen selection.
- `upstream_manifest.json` binds every adapted file to its upstream source.
- `adapted/` contains the exact C inputs and mechanical modification ledgers.
- `ADAPTER_AMENDMENT.md` records the adapter change made for the selected flow
  variants.
- `tools/build_benchmark.py` reproduces adaptation and validation after the
  corresponding upstream files are placed under `upstream/`.

No model response or aggregate experimental result is included in this source
release.
