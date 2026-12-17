# Synthetic inputs

These programs are minimal regression and demonstration inputs for the
documented C subset.

| Directory | Feature exercised |
| --- | --- |
| `string/` | token input, bounded and unbounded string transfer, stack and heap objects |
| `pointer-arithmetic/` | byte- and element-scaled pointer arithmetic at object boundaries |
| `pointer-alias/` | alias preservation and object lifetime |

The files are inputs, not recorded experimental outcomes. Expected behavior is
checked by the converter test suite and can be validated independently with
AddressSanitizer.
