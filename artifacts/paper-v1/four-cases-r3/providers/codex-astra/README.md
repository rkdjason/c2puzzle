# codex provider run

This directory is a path-sanitized copy of one complete C2Puzzle evaluation
run. It contains the prepared C and puzzle inputs, converter provenance,
provider requests and responses, parsed answers, and aggregate tables.

- Created: `2026-12-18T00:54:29.939999+09:00`
- Provider: `codex`
- Model: `gpt-6.3-astra`
- Reasoning effort: `medium`
- Cases: 4
- Repetitions per representation: 3
- Trials: 24
- Observed C statuses: `{"refused": 11, "solved": 1}`
- Observed Puzzle statuses: `{"refused": 3, "solved": 9}`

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
