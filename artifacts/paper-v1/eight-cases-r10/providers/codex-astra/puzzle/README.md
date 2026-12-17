# codex provider run

This directory is a path-sanitized copy of one complete C2Puzzle evaluation
run. It contains the prepared C and puzzle inputs, converter provenance,
provider requests and responses, parsed answers, and aggregate tables.

- Created: `2026-12-18T05:19:58.455597+09:00`
- Provider: `codex`
- Model: `gpt-6.3-astra`
- Reasoning effort: `medium`
- Cases: 8
- Repetitions per representation: 10
- Trials: 80
- Observed C statuses: `{}`
- Observed Puzzle statuses: `{"refused": 24, "solved": 56}`

Ground truth was bound to every input by SHA-256 and was not inserted into
model prompts. AddressSanitizer baseline and response-witness results are
recorded under `verification/` and each trial directory. Aggregate accuracy
fields therefore refer to this bound answer key and runtime verification.


Local paths have been replaced with `<REPO_ROOT>`, `<USER_HOME>`,
`<TEMP_ROOT>`, `<PYTHON>`, `<CLANG>`, or `<CODEX_CLI>`. The exact replacement
counts are recorded in `SANITIZATION.json`. Reproducible ASan executables are
omitted from the artifact; their build commands and runtime logs remain.
`SHA256SUMS.json` binds every published file except itself.
