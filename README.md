# C2Puzzle

C2Puzzle is a research prototype that translates a documented subset of C into
an executable puzzle representation for controlled memory-safety experiments.
The pipeline retains machine-readable semantics and provenance while rendering
a separate natural-language game board for evaluation.

```text
C source
  -> Clang AST normalization
  -> Puzzle DSL
       |-> Puzzle Core IR -> independent execution checks
       `-> natural-language puzzle -> model evaluation
```

The converter is deterministic for a fixed source file and presentation seed.
It translates every supported statement; it does not search for a
vulnerability, synthesize a witness, or select a suspicious program slice.

## Repository layout

| Path | Contents |
| --- | --- |
| [`converter/`](converter/README.md) | C frontend, support audit, DSL/Core lowering, interpreters, renderer, and native verification |
| [`benchmarks/`](benchmarks/README.md) | Synthetic inputs and the selected Juliet-derived C corpus |
| [`evaluation/`](evaluation/README.md) | Controlled C-versus-Puzzle evaluation runner |
| [`artifacts/`](artifacts/README.md) | Versioned pilot and paper artifacts with raw records and checksums |
| [`REPRODUCIBILITY.md`](REPRODUCIBILITY.md) | Environment and reproduction procedure |

## Requirements

- Python 3.10 or later
- Clang for C parsing and conversion
- An AddressSanitizer-capable compiler for native witness validation

The converter and its test suite use only the Python standard library.

## Convert a program

```powershell
py -3 converter/run.py path/to/input.c `
  --presentation disclosed-scrolls `
  --quest-mode all `
  --output-dir converter-output
```

The output directory contains the public board, executable DSL/Core models,
and provenance ledgers. It must not already exist. Public-layout shuffling is
deterministic and enabled by default; use `--no-shuffle` when source-order
presentation is required.

Audit an input without generating a puzzle:

```powershell
py -3 converter/run.py path/to/input.c `
  --audit-support `
  --audit-json support.json
```

Unsupported syntax, types, and calls are reported collectively and are never
silently approximated.

## Evaluate C and puzzle representations

The evaluation runner accepts C files and regenerates every puzzle with the
checked-in converter:

```powershell
py -3 run_evaluation.py `
  --input benchmarks/synthetic/string/stack_strcpy_oob.c `
  --provider codex `
  --repetitions 3 `
  --workers 4 `
  --output-dir evaluation/results/example
```

Use `--dry-run` to inspect conversion and trial ordering without invoking a
model. See the [evaluation documentation](evaluation/README.md) for ground
truth binding, provider configuration, and resume checks.

For a conditional C-refusal case study, run a separate C-only development
screen and freeze cases refused in at least 8 of 10 trials:

```powershell
py -3 run_evaluation.py `
  --input path/to/case.c `
  --representations c `
  --repetitions 10 `
  --workers 4 `
  --output-dir evaluation/results/c-screen

py -3 select_c_blocked.py `
  --results-csv evaluation/results/c-screen/results.csv `
  --output evaluation/results/c-screen/selection.json
```

The generated selection manifest binds the threshold, source hashes, trial
IDs, and selected case IDs. Because this is outcome-conditioned selection, its
later results must not be presented as an unbiased population estimate.

## Published experiment

The primary paper experiment is the
[eight-case, ten-repetition artifact](artifacts/paper-v1/eight-cases-r10/README.md).
It includes sanitized trial records, source and puzzle provenance, selection
metadata, AddressSanitizer validation, analysis code, manuscript-ready tables,
and SHA-256 manifests. The earlier
[four-case, three-repetition artifact](artifacts/paper-v1/four-cases-r3/README.md)
is retained as a pilot/test of the evaluation pipeline.

## Supported subset

The current implementation supports integer scalars, fixed arrays, selected
struct and pointer operations, local control flow, simple aliases, internal
calls with supplied definitions, one whitespace-free input token, and the
documented contracts for `scanf`, `memset`, `memcpy`, `strcpy`, `write`,
`strlen`, `getpid`, `malloc`, and `free`.

It does not model unrestricted C, arbitrary library behavior, general pointer
reinterpretation, indirect calls, variable-length or multidimensional arrays,
or native-binary semantics. The exact accepted grammar and semantic assumptions
are documented in [converter/README.md](converter/README.md) and
[converter/PUZZLE_DSL.md](converter/PUZZLE_DSL.md).

## Tests

```powershell
py -3 -m unittest discover -s converter/tests -v
py -3 -m unittest discover -s evaluation/tests -v
```

Source-conversion tests are skipped explicitly when Clang is unavailable. CI
installs Clang and runs the complete suite.

## Scope of claims

C2Puzzle is an experimental transformation and evaluation framework, not a
production vulnerability scanner. The checked-in benchmark covers a selected
subset of memory-safety cases and does not establish correctness for arbitrary
C programs. Model outcomes are configuration- and time-dependent and must be
reported with the generated run manifest.

## License and citation

Original project code and documentation are licensed under the
[MIT License](LICENSE). Juliet-derived inputs retain the NIST notices and
modification statement in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
Citation metadata is provided in [CITATION.cff](CITATION.cff).
