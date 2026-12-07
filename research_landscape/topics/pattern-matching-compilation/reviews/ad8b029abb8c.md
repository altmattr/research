---
schema_version: 3
paper_id: ad8b029abb8c
stage: full_text
model: claude-opus-5-5
reviewed_at: '2026-12-07'
confidence: medium
filters:
  topic_match:
    answer: 'yes'
    rationale: Borderline. The paper is mainly about data representation, but it specifies how a match
      on an unboxed constructor is compiled (a test on the scrutinee's head against a head shape), with
      an OCaml implementation.
  interesting_question:
    answer: 'yes'
    rationale: Safe selective unboxing removes the need for unsafe Obj tricks in performance-critical
      libraries (Zarith), and it changes what a constructor test means at runtime.
  method_answers_question:
    answer: 'yes'
    rationale: A formal no-confusion analysis plus an implementation in the OCaml compiler, a case study,
      and a termination proof suit the claims.
  claims_checkable:
    answer: 'yes'
    rationale: Head shapes, the normalisation judgment and the termination algorithm are fully specified,
      with proofs in the arXiv appendices. The benchmark setup is barely described.
  claims_hold:
    answer: 'yes'
    rationale: The formal claims are supported. The performance claim (20%) rests on one synthetic microbenchmark,
      and the authors themselves say most code will see no gain.
  concrete_claims:
    answer: 'yes'
    rationale: A concrete acceptance criterion (no duplicate heads), a 20% speedup on Zarith with the
      same machine code as the unsafe version, and a correctness and completeness theorem.
  language_pattern_matching:
    answer: 'yes'
    rationale: Matching on algebraic data types in OCaml; unboxing changes how constructor patterns are
      tested.
  compilation_or_implementation:
    answer: 'yes'
    rationale: Section 3.6 and Section 4 describe compiling matches on unboxed constructors as head-shape
      membership tests, at the cost of an ordinary tag check, in a prototype OCaml compiler.
  general_purpose_language:
    answer: 'yes'
    rationale: OCaml; formal treatment is language-agnostic and compared with GHC, MLton, F#, Scala and
      Rust.
  technical_contribution:
    answer: 'yes'
    rationale: A new language feature with a static analysis, a matching scheme and a new on-the-fly termination
      algorithm.
fields:
  research_question: Can ML sum types selectively unbox constructors (represent C(x) as x) while statically
    ruling out confusion, and how do matching and type unfolding then work?
  study_type: Language feature design with formal static analysis, a compiler prototype, a case study
    and a decidability proof.
  main_claims: |
    - Constructor unboxing is safe if the head shapes of all constructors in the type's sum normal form are disjoint.
    - A match on an unboxed constructor compiles to "head of scrutinee ∈ head shape of argument type"; with OCaml heads (immediate value / block tag) this costs the same as a normal constructor check.
    - Computing sum normal forms is the halting problem for the first-order λ-calculus with recursion; their on-the-fly cycle detection is correct and complete.
    - The algorithm resembles Prosser's 1986 cpp macro-expansion algorithm.
  key_findings: |
    - Zarith: safe unboxed version generates the same machine code as the unsafe Obj version, and is ~20% faster than the boxed version (synthetic microbenchmark).
    - Ropes: ~30% in an earlier proposal, measured with unsafe code.
    - Most OCaml code gains nothing: minor-heap allocation is cheap, and hot code already avoids boxing.
    - Non-consecutive closure tags (247, 249) make the generated switch slightly worse.
  limitations: |
    - Stated: shape cycles are rejected even when harmless; transformation-based unboxing ("unboxed by") and shape constraints on type variables are not implemented; head definitions are tied to the OCaml runtime and portability (js_of_ocaml) is unresolved; FFI shape annotations are trusted.
    - Not addressed: the compilation part is one short section with no details of how head tests are woven into OCaml's matrix compiler; no measurement of matching cost; only microbenchmarks.
  data_availability: Prototype OCaml compiler (an anonymised repository was given to reviewers; no public
    link in the text). Proofs are in the appendices of arXiv 2311.07369.
  evidence_strength: Strong for the formal analysis and termination result. Weak for performance (one
    synthetic microbenchmark), and the compilation claim is asserted rather than measured.
  relevance: Shows how data representation changes constructor-test compilation. It is the closest
    OCaml counterpart to Rust niche-filling, and a contrast to Ribbit (0761ecdf806a), which needed decision
    trees for irregular layouts.
  languages: OCaml (strict); comparison with Haskell, MLton SML, F#, Scala, Rust.
  compiler_or_ir: Experimental OCaml compiler (type checker shape analysis plus the existing matrix-based
    pattern-match compiler).
  evaluation_method: Pen-and-paper proofs (appendix); Zarith case study with a synthetic microbenchmark;
    worked examples.
  claim_kind: formal, implementation-based, empirical
indexes:
  patterns:
    unboxed_constructor: covered
  schemes:
    representation_aware_dispatch: primary
    backtracking_automaton: mentioned
    decision_tree: mentioned
new_index_keys:
  patterns:
    unboxed_constructor: Constructor patterns whose constructor has no runtime tag of its own (unboxed,
      niche-filled or custom layout), so the test must inspect the argument's representation.
  schemes:
    representation_aware_dispatch: Constructor tests compiled against the runtime data layout (immediate
      bit, block tag, niches, bit fields) rather than an abstract constructor index.
---

# Summary

The paper adds `[@unboxed]` on individual constructors of OCaml sum types, so
that `Small of int [@unboxed]` is represented as the bare int. A definition is
accepted only if the constructors' head shapes are disjoint. A head shape is a
multiset of heads, the immediate value or block tag of a value. Computing head
shapes requires unfolding recursive type definitions, which amounts to deciding
termination of the first-order λ-calculus with recursion. The authors give an
on-the-fly cycle-detection algorithm, prove it correct and complete, and relate
it to cpp's macro-expansion rules. For pattern matching, a test on an unboxed
constructor becomes "is the scrutinee's head in this shape?". For OCaml's heads,
that costs the same as a normal tag test. In the Zarith case study, the safe
unboxed code compiles to the same machine code as the unsafe hand-written
version, and is about 20% faster than the boxed version.

# Review

A good paper, but its pattern-matching content is thin. The compilation story
is one page: replace "tag = k" with "head ∈ shape(τ)", which is sound because
the analysis guarantees disjoint heads. There is no detail on how this fits into
OCaml's matrix-based match compiler, how multi-tag shapes become switch ranges
(the closure-tag aside hints this matters), or what it does to jump tables. The
authors' guess that matrix compilation stays adequate is untested. Ribbit
(0761ecdf806a) reached the opposite conclusion for richer layouts, which is the
interesting tension for this topic.

What's useful here:

- It makes the "constructor test = representation test" idea precise and gives
  a clean soundness condition for it.
- It sets up a direct comparison with Rust niche-filling, which happens only
  when all constructors can be unboxed, is purely heuristic, and is sometimes
  slower to match.

The termination result and the cpp connection are the paper's real centre of
gravity, but they're irrelevant to this topic. Performance evidence is one
microbenchmark, and the authors are candid that gains are rare.

Cite it for representation-aware constructor dispatch, not for match
compilation algorithms.

| Pattern kind | Coverage |
|---|---|
| Unboxed constructor patterns | Covered: compiled to a head-shape membership test |
| Ordinary constructor patterns | Mentioned: immediate/block bit, then tag switch (existing OCaml scheme) |
| Constructors with representation transforms (`unboxed by`) | Mentioned: proposed, not implemented; matching would undo the transform |
| Nested, guards, or-patterns, literals, views | Not covered |

# Human Review

<!-- Your notes go here. -->
