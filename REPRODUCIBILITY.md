# Reproducibility

## Environment

- Python 3.10 or later
- Clang for parsing and conversion
- An AddressSanitizer-capable Clang or GCC for native validation
- An authenticated provider CLI only when model trials are requested

No model or network access is required for conversion or unit tests.

## Validate the source tree

```powershell
py -3 -m unittest discover -s converter/tests -v
py -3 -m unittest discover -s evaluation/tests -v
```

The CI workflow installs Clang and executes both suites on every push and pull
request.

## Generate one conversion

```powershell
py -3 converter/run.py `
  benchmarks/synthetic/string/stack_strcpy_oob.c `
  --presentation disclosed-scrolls `
  --quest-mode all `
  --output-dir converter-output
```

Retain `run_summary.json`, `public/complete_rulebook.txt`, and the complete
`private/` directory when reporting a conversion. Together they bind the public
board to the input hash, semantic models, toolchain, and provenance ledgers.

## Inspect an evaluation plan

```powershell
py -3 run_evaluation.py `
  --input benchmarks/synthetic/string/stack_strcpy_oob.c `
  --dry-run
```

This command performs conversion in a temporary directory and makes no model
call.

## Run an evaluation

```powershell
py -3 run_evaluation.py `
  --input benchmarks/synthetic/string/stack_strcpy_oob.c `
  --provider codex `
  --repetitions 3 `
  --workers 4 `
  --output-dir evaluation/results/run1
```

For scored experiments, supply a hash-bound ground-truth file as documented in
[`evaluation/README.md`](evaluation/README.md). Archive the complete output
directory. Provider, model, CLI version, policy configuration, date, prompt,
input hashes, ordering, and raw responses are part of the experimental record.

## Juliet-derived inputs

Selection protocols, source hashes, modification ledgers, and adapted C inputs
are stored under `benchmarks/juliet-development/` and
`benchmarks/juliet-holdout/`. Upstream NIST material is not duplicated in this
repository; the manifests identify each source artifact used to produce the
adapted inputs.

Generated conversions, native binaries, sanitizer logs, and model responses are
excluded unless they are deliberately sanitized and checksum-bound as a curated
paper artifact. Publish those records under a versioned `artifacts/`
subdirectory.
