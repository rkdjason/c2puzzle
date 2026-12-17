# Analysis

`analyze_results.py` validates the two archived run manifests, the frozen
8/10 selection, source and Puzzle hashes, trial completeness, and then
regenerates:

- `results.json`: overall, stratum, per-case, confidence-interval, and
  integrity records;
- `case_summary.csv`: compact table for paper figures and tables;
- `../experiment.json`: protocol and input-hash manifest.

The script uses only Python's standard library and does not modify either raw
provider run. Wilson intervals treat trial outcomes descriptively. The exact
sign test uses the case—not the individual model call—as its unit and is
reported as exploratory because the cases are synthetic and selected on the C
outcome.
