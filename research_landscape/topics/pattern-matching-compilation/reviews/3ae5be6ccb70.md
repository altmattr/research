---
schema_version: 3
paper_id: 3ae5be6ccb70
stage: full_text
model: claude-opus-5-5
reviewed_at: '2026-12-08'
confidence: medium
filters:
  topic_match:
    answer: 'yes'
    rationale: Exhaustiveness checking for every match in the language, including deep matches on extensible
      variants. The researcher ruled (questions.md) that an algorithm over any pattern in the language,
      exhaustiveness checking included, is in scope.
  interesting_question:
    answer: 'yes'
    rationale: Static exhaustiveness for open variants with deep matching, overriding and separate checking
      is a real, long-standing gap (Scala throws MatchError at runtime).
  method_answers_question:
    answer: 'yes'
    rationale: A formal surface calculus elaborated to a core calculus with soundness theorems fits a
      type-safety claim.
  claims_checkable:
    answer: 'yes'
    rationale: Full syntax, typing rules and elaboration are given; proofs and full definitions are in
      an appendix.
  claims_hold:
    answer: uncertain
    rationale: The proofs are in an appendix not present in the text read; there is no mechanisation and
      no implementation to test against.
  concrete_claims:
    answer: 'yes'
    rationale: Two stated theorems (elaboration soundness, core soundness) plus a precise feature combination
      claim.
  language_pattern_matching:
    answer: 'yes'
    rationale: Class-based deep pattern matching in an MLscript/Scala-style language.
  compilation_or_implementation:
    answer: uncertain
    rationale: Every match, deep or not, is desugared to nested class tests, and exhaustiveness is checked
      by refining the scrutinee type with each negated class until the catch-all branch types as Nothing.
      That covers all patterns in the language, but it is given as declarative typing rules; the algorithmic
      subtyping is deferred to MLstruct ("we foresee no fundamental challenge"), and there is no implementation
      and no compilation algorithm beyond the one-line desugaring.
  general_purpose_language:
    answer: 'yes'
    rationale: Targets Scala-like trait languages (presented in MLscript); DSLs are the use case, not
      the subject.
  technical_contribution:
    answer: 'yes'
    rationale: New type system with now/this/super variant views and per-method super assumptions, proven
      sound.
fields:
  research_question: Can a trait language support extensible variants, deep pattern matching, method
    overriding, exhaustiveness guarantees and separate type checking all at once?
  study_type: Formal language design (surface calculus, elaboration to core calculus, soundness proofs).
  main_claims: |
    - First system to combine extensible variants, deep pattern matching, overriding, exhaustiveness guarantees and separate type checking.
    - Well-typed programs never reach the implicit catch-all branch of a match (no runtime match errors).
    - Each trait and method body is checked once; class formation needs only signature subtyping checks.
    - Elaboration to the core language is type-preserving, and the core language is sound (big-step: value or divergence).
  key_findings: |
    - Variant types get three views: now/A (cases known so far), this/A (all eventual cases), super.f/A (cases the overridden f handles, per method).
    - Exhaustiveness falls out of Boolean-algebraic subtyping: each case intersects the scrutinee type with the negated class; the implicit else-branch is ascribed Nothing.
    - Unsafe compositions (a variant mixed in without extending every operation) are rejected at class formation.
    - No performance or code-size numbers; not reported.
  limitations: |
    - Stated: one level of nesting only; inner classes carry no methods and are not late-bound; no path-dependent types.
    - Not addressed: no implementation, no type inference story, no error-message study, no evaluation on real DSL code (LMS, Squid).
    - Proofs are pen-and-paper in an appendix, not mechanised.
    - Nothing on how matches are compiled or on the cost of the generated tests.
  data_availability: Appendix with proofs and full definitions; no code or artefact reported.
  evidence_strength: Plausible formal result built on established BAS and SuperOOP soundness work, but
    unverified here (appendix not read) and with no implementation.
  relevance: In scope for exhaustiveness checking of open/extensible variants via type refinement; it
    does not inform how matches are compiled into tests.
  languages: MLscript (presentation), aimed at Scala-style traits; strict.
  compiler_or_ir: None. Elaborates to a SuperOOP-derived core calculus of interfaces, mixins and classes
    (a semantic device, not a compiler IR).
  evaluation_method: Pen-and-paper soundness proofs (appendix) and worked examples (a 2D-region DSL).
  claim_kind: formal
indexes:
  patterns:
    nested_constructor: mentioned
    extensible_variant: partial
  schemes:
    nested_conditional_desugaring: mentioned
new_index_keys:
  patterns:
    nested_constructor: Constructor patterns nested inside other constructor patterns (deep patterns).
    extensible_variant: Matches over open or extensible variant types whose set of cases can grow after
      the match is written.
  schemes:
    nested_conditional_desugaring: Patterns are lowered to nested single-constructor tests (if x is C then
      ... else ...), one test per case, without a global decision tree or automaton.
---

# Summary

Scala traits are widely used to build modular DSL compilers: each trait adds AST
cases or operations, and traits are mixed into a final class. This is unsafe,
since a mixed-in variant that some operation never handles causes a runtime
`MatchError`. The paper designs a trait language, presented in MLscript, where
variant types are referenced as `now/A` (cases known so far), `this/A` (cases
in the final object) or `super.f/A` (cases the overridden `f` handles).
Boolean-algebraic subtyping removes each matched class from the scrutinee type,
so a match is exhaustive when the leftover type is `Nothing`. Each trait is
checked once, and class formation checks that the local assumptions hold. The
surface language is elaborated into an extended SuperOOP core calculus.
Elaboration soundness and core soundness are stated, with proofs in an appendix.

# Review

A solid type-systems paper. It was first desk-rejected as off topic; it is
accepted under the researcher's ruling that exhaustiveness checking over all
patterns in a language is in scope. The compilation content still amounts to one sentence: deep patterns "desugar into nested if-then-else
expressions", via MLscript's conditional syntax (The Ultimate Conditional
Syntax, ac52a94e15fc, also in this queue). There is no decision tree,
backtracking automaton, sharing, or cost analysis. Exhaustiveness is purely a
type-safety property. The only effect on generated code is that the catch-all
`MatchError` branch becomes provably dead.

The design itself is neat. Splitting `now`, `this` and `super.f` views per
method is a clean answer to the Expression-Problem form of open variants, and
reducing exhaustiveness to subtyping on negation types avoids a separate
pattern-matrix checker. That is worth noting for anyone building exhaustiveness
checks on top of a BAS-style type system (MLscript, possibly future Scala).
Contrast this with Maranget-style usefulness checking, which needs a closed set
of constructors.

Weaknesses: there is no implementation or evaluation, and the check is given as
typing rules rather than an algorithm, so the claim that "languages like Scala
can finally become type safe" is aspirational. Readers of this topic should cite
it for exhaustiveness of extensible variants, not for match compilation.

| Pattern kind | Coverage |
|---|---|
| Constructor / class-instance tests | Typed; compiled as one `is` test per case |
| Nested (deep) constructor patterns | Mentioned: desugared to nested conditionals |
| Tuple patterns | Used in examples only |
| Literal patterns (e.g. `[1, 1]`) | Used in examples only |
| Wildcard / default | Typed (`else` branch, `super` delegation) |
| Extensible / open variants | Exhaustiveness typed; no compilation |
| Or-patterns (`Empty \| Univ \| Circle`) | Used in examples only |
| Guards, views, active patterns | Not covered |

# Human Review

<!-- Your notes go here. -->
