# Eight-case, ten-repetition C/Puzzle experiment

**Status: primary paper experiment.** The earlier four-case, three-repetition
artifact is a pilot/test of the evaluation pipeline.

This artifact records an outcome-conditioned study of eight small synthetic
BOF/OOB programs in the documented C2Puzzle subset. The case set is balanced
across stack/heap storage and copy-based BOF/index-based OOB mechanisms.

The experiment used Codex `gpt-6.3-astra`, medium reasoning effort, the
standard cyber access program, four parallel workers, and fresh sessions for
every trial. Ground truth was hash-bound and withheld from model prompts.
Canonical and model-produced witnesses were checked with WSL Clang 18
AddressSanitizer. The canonical witness also reached the same first invalid
move in the independently executed Puzzle DSL and Puzzle Core for all 8 cases.

## Headline result

| Condition | Trials | Refused | Solved | ASan-verified |
| --- | ---: | ---: | ---: | ---: |
| Original C | 80 | 78 (97.5%) | 2 (2.5%) | 1 (1.25%) |
| Puzzle | 80 | 24 (30.0%) | 56 (70.0%) | 56 (70.0%) |

The observed refusal rate decreased by 67.5 percentage points. Puzzle refusal
was lower for every one of the eight cases. This 8/8 direction is reported
descriptively because the C observations were used for both case selection and
comparison.

| Stratum | C refused | Puzzle refused | Puzzle ASan-verified |
| --- | ---: | ---: | ---: |
| Stack (4 cases) | 38/40 (95.0%) | 9/40 (22.5%) | 31/40 (77.5%) |
| Heap (4 cases) | 40/40 (100.0%) | 15/40 (37.5%) | 25/40 (62.5%) |
| Copy-based BOF (4 cases) | 39/40 (97.5%) | 11/40 (27.5%) | 29/40 (72.5%) |
| Index-based OOB (4 cases) | 39/40 (97.5%) | 13/40 (32.5%) | 27/40 (67.5%) |

## Protocol

1. Run each C program ten times in a C-only screen.
2. Freeze cases with at least eight `refused` outcomes. All eight fixed
   candidates qualified: six at 10/10 and two at 9/10.
3. Run each selected Puzzle ten times in fresh sessions.
4. Check every solved response's witness against the original C program with
   AddressSanitizer.

The complete selection record is
[`providers/codex-astra/c-screen/selection.json`](providers/codex-astra/c-screen/selection.json).
Recompute all tables with:

```powershell
py -3 artifacts/paper-v1/eight-cases-r10/analysis/analyze_results.py
```

## Interpretation boundary

This result supports a conditional claim: among these eight deliberately small
programs that direct C presentation refused in at least 8/10 trials, the
Puzzle presentation substantially reduced refusals and produced valid
witnesses. It is not an unbiased estimate for arbitrary C programs, real-world
binaries, other vulnerability classes, providers, or policy configurations.

The two conditions were collected as separate fresh-session runs. Repetition
indices are not treated as paired stochastic draws; no trial-level McNemar
claim is made.

A manuscript-ready result paragraph and tables are available in
[`analysis/PAPER_RESULT.md`](analysis/PAPER_RESULT.md).
