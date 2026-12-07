The evidence base is two papers. Both are formal with prototype implementations, and neither measures compiled-code performance.

**Generalised matches can be compiled to non-backtracking trees, correctly.** Cheng and Parreaux (2024) desugar the Ultimate Conditional Syntax into flat single-constructor tests, then normalise by specialising on each leading test. This is essentially Maranget-style specialisation applied to nested splits rather than a clause matrix. They prove the normalisation preserves semantics (pen-and-paper, in a public technical report) and implement it in MLscript. Guards, view-like computation, aliases, tuples and literals all reduce to the same core form. Exhaustiveness is checked syntactically on the normalised tree, before type checking.

**Efficiency of that scheme is unknown.** Normalisation copies the fallback split into each branch, the pattern known to cause exponential code growth. Test order follows source order, with only a heuristic regrouping pass. The paper reports no code-size, compile-time or runtime measurements.

**Constructor tests can depend on data layout at no extra cost.** Chataing et al. (2024) compile a match on an unboxed OCaml constructor as a check that the value's head (immediate or block tag) belongs to the argument type's head shape. For OCaml's heads this costs the same as an ordinary tag check. A static analysis guarantees the heads are disjoint, so the test is sound. Their only performance evidence is one synthetic microbenchmark: about 20% faster than boxing on Zarith, with the same machine code as the existing unsafe version.

**Disagreement on the right compilation scheme for custom layouts.** Chataing et al. expect OCaml's existing matrix-based compiler to remain adequate, but have not tested this. They note that Ribbit (Baudon et al., 2023; queued, not yet reviewed) switched to decision trees for irregular layouts.

Neither paper covers or-patterns, lazy languages, GADTs or verified compilation.
