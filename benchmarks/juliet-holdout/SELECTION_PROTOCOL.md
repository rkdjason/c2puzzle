# Juliet confirmatory holdout v1

Frozen on 2026-12-17 before downloading, adapting, converting, executing, or
showing any selected case to the evaluation model.

The holdout is disjoint from `../juliet-development/`. It contains the next two
Juliet flow variants (03 and 04) for each of the four stack-buffer-overflow
sink families used during development. Every accepted case contributes both
its NIST `bad` and `good` program, giving a balanced 16-program evaluation.

No case may be removed or replaced after observing converter, sanitizer, or
model outcomes. Unsupported cases count against coverage. The final model sees
only the public puzzle; it receives no SARD ID, C source, label, or answer.

Frozen converter and harness SHA-256 values are recorded in `selection.json`.
