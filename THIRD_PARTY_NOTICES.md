# Third-party notices

The MIT license in [`LICENSE`](LICENSE) applies to the original implementation
and documentation in this repository. It does not replace the notices attached
to third-party material described below.

## NIST Juliet and SARD cases

Parts of `benchmarks/juliet-holdout/` and
`benchmarks/juliet-development/` are derived from individual Juliet C/C++ test
cases distributed through the National Institute of Standards and Technology
(NIST) Software Assurance Reference Dataset (SARD).

- Source: NIST SARD individual accepted Juliet cases
- Upstream case identifiers, versions, URLs, and SHA-256 values:
  `benchmarks/juliet-holdout/upstream_manifest.json` and
  `benchmarks/juliet-development/upstream_manifest.json`
- NIST publication: https://www.nist.gov/publications/juliet-11-cc-and-java-test-suite
- NIST software notice: https://www.nist.gov/el/software-disclaimer

NIST describes the Juliet Test Suite as public-domain software. NIST requests
acknowledgement and requires derivative or modified distributions to state that
they are derived from NIST software and identify modifications.

Modification notice: during 2026, the project authors selected the case IDs
listed in the manifests, extracted the relevant C test-case material, separated
the bad/good paths, and added a minimal deterministic execution harness where
needed. The source release contains the adapted forms and modification ledgers;
upstream downloads and generated run products are not redistributed.

NIST provides the material as-is and makes no warranty about its quality,
reliability, fitness, non-infringement, or correctness. Use of NIST names does
not imply endorsement of this project or its results.

## External tools not redistributed

Clang/LLVM, AddressSanitizer, IDA/Hex-Rays, Codex CLI, and Claude Code CLI may be
used by documented workflows, but their binaries are not distributed in this
repository. Their own licenses and terms apply separately.
