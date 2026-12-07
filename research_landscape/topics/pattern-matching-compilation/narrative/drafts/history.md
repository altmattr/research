Only two accepted papers so far, both from 2024, so there is no history to tell yet beyond what they say about earlier work.

Both papers place themselves against the classic line of match compilation: clause-matrix algorithms (Cardelli's HOPE compiler; Le Fessant and Maranget's backtracking automata; Maranget's decision trees with necessity heuristics), tree-transformation approaches (Augustsson, Wadler) and DAG automata. That literature assumes ML-style `match`: one scrutinee, a fixed set of constructors, and patterns without interleaved computation. None of those papers has been reviewed here yet.

The 2024 work extends that setting in two different directions:

- **Richer match forms.** Cheng and Parreaux (2024) generalise matching to a conditional syntax with guards, bindings and computation interleaved between tests, and must rebuild compilation from scratch.
- **Richer data layouts.** Chataing et al. (2024) let constructors have no tag at runtime (unboxing), so a constructor test becomes a test on the value's representation.
