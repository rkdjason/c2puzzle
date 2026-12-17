# Holdout adapter amendment

The frozen selection was not changed. The first build processed SARD 63074
bad/good, then stopped before SARD 63075 because the isolation adapter copied
the selected `OMITBAD`/`OMITGOOD` section but omitted file-scope
`static const int` declarations used by Juliet flow variant 04.

Before any holdout puzzle was sent to a model, the adapter was amended to
replace references to such constants with their exact declared integer value.
This is constant propagation only: it changes no buffer extent, copy length,
branch outcome, or NIST label. All eight preregistered cases remain in place.

- Frozen harness SHA-256: `48183a6f60ac2aab12052c5af75c21f4a85bf6a329e1d7032df7718272cb7eff`
- Amended harness SHA-256: `ff9620aab4a83876470dd6710fbf694c53f068936a81c1ed0ceb426beceffc63`
- Amendment: `fold_file_scope_integer_constant`
