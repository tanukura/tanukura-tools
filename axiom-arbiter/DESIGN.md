# Axiom Arbiter design notes

* Pure-Python, zero daemons; heavy runtimes (Lean 4) are optional and detected at call time.
* Verdict ladder: `REJECTED` < `STATIC_ONLY_UNVERIFIED` < `VERIFIED_FORMAL`; receipts add `VERIFIED_EMPIRICAL` /
  `VERIFIED_FORMAL_AND_EMPIRICAL`. A missing Lean binary can never be reported as verified.
* The numerical sandbox interprets a whitelisted AST (no eval/exec/imports/attribute access/comprehensions).
* Tool return values are JSON-safe; image results are `pydantic_ai.ToolReturn` + `BinaryContent(image/png)`.
