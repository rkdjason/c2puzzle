# Analysis

`analyze_results.py` validates the two archived run manifests, the frozen
8/10 selection, source and Puzzle hashes, trial completeness, and then
regenerates:

- `results.json`: overall, stratum, per-case, confidence-interval, and
  integrity records;
- `case_summary.csv`: compact table for paper figures and tables;
- `../experiment.json`: protocol and input-hash manifest.

The script uses only Python's standard library and does not modify either raw
provider run. Wilson intervals summarize trial outcomes. The number of cases
whose Puzzle refusal rate is lower is reported descriptively because the C
observations were used for both case selection and comparison.
