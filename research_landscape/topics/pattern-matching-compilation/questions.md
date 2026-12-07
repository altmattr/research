# Questions for the researcher

Agents add a `## question` section when they need a human decision. Answer by
adding a line starting `A:` under the question (more lines may follow).
Questions without an answer appear on TODO.html.

## Should papers about exhaustiveness checking or data representation, with little or no compilation content, be accepted?

3ae5be6ccb70 (exhaustiveness typing for extensible variants, no compilation algorithm) was rejected. ad8b029abb8c (unboxed constructors: about one page on compiling constructor tests) was accepted as borderline. A ruling keeps later reviews consistent and may flip one of these two.

A: If there is an algorithm that operates over any pattern in then language, then include it.  That can include exhaustiveness checking.
