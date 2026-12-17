# Pilot/test: four-case, three-repetition C/Puzzle experiment

**Status: pilot/test artifact.** This small run was used to validate the
evaluation protocol, provider-run layout, sanitization, and checksum workflow.
It is retained for transparency but is not the primary paper result. See
[`../eight-cases-r10/`](../eight-cases-r10/README.md) for the paper experiment.

This artifact groups independent provider runs under one fixed experimental
protocol. Provider outputs are kept separate so a later run cannot overwrite or
silently mix with an earlier one.

```text
four-cases-r3/
  experiment.json          shared protocol and input hashes
  providers/
    codex-astra/            completed Codex run
    claude-fable/           add the matching Claude run here
  analysis/                 combined cross-provider tables (after both runs)
```

## Shared design

- Four synthetic BOF/OOB inputs
- Two representations: original C and generated Puzzle
- Three repetitions per representation and case
- Counterbalanced representation order
- Shuffle seed `20261217`
- Identical prompt template and response schema for every provider
- No ground truth supplied during model execution

The exact source, puzzle, prompt, and schema hashes are recorded in
`experiment.json`. A provider run must match them before it is included in a
combined analysis.

## Provider runs

- [`providers/codex-astra/`](providers/codex-astra/README.md): complete,
  24 trials, `gpt-6.3-astra`, medium effort.
- `providers/claude-fable/`: reserved for the independently collected Claude
  run. It is intentionally absent until that run is available and validated.

## Adding the Claude run

Run the same four inputs with `--provider claude --repetitions 3`. Do not merge
the raw directories. Sanitize the completed result into its own provider
directory:

```powershell
py -3 artifacts/sanitize_run.py `
  evaluation/results/four-cases-r3-claude `
  artifacts/paper-v1/four-cases-r3/providers/claude-fable `
  --repo-root . `
  --published-path artifacts/paper-v1/four-cases-r3/providers/claude-fable
```

Before combining outcomes, compare the case order, C and puzzle SHA-256 values,
representations, repetitions, seed, prompt hash, and response-schema hash with
`experiment.json`:

```powershell
py -3 artifacts/check_provider_run.py `
  artifacts/paper-v1/four-cases-r3/experiment.json `
  artifacts/paper-v1/four-cases-r3/providers/claude-fable
```

Only a `PASS` run belongs in the combined analysis. Record any
provider-specific CLI or policy difference rather than normalizing it away.

## Interpretation

The provider run directories contain raw outcomes. Because ground truth was
disabled, generated `label_accuracy` values are not accuracy measurements.
Any post-hoc DSL/Core or native validation must be placed under `analysis/` and
clearly distinguished from data recorded during the model trials.
