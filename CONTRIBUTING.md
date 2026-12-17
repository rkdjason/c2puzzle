# Contributing

Contributions should remain within the documented C subset and preserve the
fail-closed behavior of unsupported syntax, types, and calls.

Before submitting a change, run:

```powershell
py -3 -m unittest discover -s converter/tests -v
py -3 -m unittest discover -s evaluation/tests -v
```

New conversion rules should include:

- a supported and rejected input fixture;
- DSL/Core differential checks;
- a public-rendering regression check;
- provenance or ledger coverage; and
- updated scope documentation.

Do not submit proprietary binaries, IDA databases, private decompilation
artifacts, credentials, model session data, or vulnerability material without
clear redistribution permission and disclosure approval. Third-party fixtures
must include source, version, hash, license, and modification notices.
