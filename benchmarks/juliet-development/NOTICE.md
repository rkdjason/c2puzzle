# NIST Juliet modification notice

This directory contains material derived from NIST SARD Juliet C/C++ cases.
NIST describes Juliet as public-domain software and requests acknowledgement.
See [`../../THIRD_PARTY_NOTICES.md`](../../THIRD_PARTY_NOTICES.md) for the
upstream notice and links.

Project modifications made in 2026 include selecting the exact cases recorded
in `upstream_manifest.json`, extracting bad/good paths, adding deterministic
standalone harnesses, and generating support-audit, DSL, Core, public puzzle,
runtime-verification, and model-evaluation artifacts. Original downloaded case
material is retained under `upstream/`; project-specific forms are under
`adapted/` and `runs/`.
