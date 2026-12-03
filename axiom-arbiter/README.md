<div align="center">

<a href="https://github.com/tanukura">
  <img src="docs/assets/tanukura-bento-shield.svg" alt="Tanukura Bento Suite v0.0.1" width="328" />
</a>

<br />

# Axiom Arbiter (`axiom-arbiter`)

**Formal Lean 4 &amp; Numerical Claim Verification with Standards-Governed Audit Cards and Signed Science Receipts**

<p>
  <a href="https://github.com/tanukura"><img src="https://img.shields.io/badge/Tanukura-Bento_v0.0.1-BA2F1D?style=flat" alt="Tanukura Bento v0.0.1" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0EA5E9?style=flat" alt="License MIT" /></a>
  <a href="DESIGN.md"><img src="https://img.shields.io/badge/Docs-DESIGN.md-10B981?style=flat" alt="Design Doc" /></a>
  <img src="https://img.shields.io/badge/Engine-Lean_4_%2B_AST_Interpreter-06B6D4?style=flat" alt="Lean 4 + AST Interpreter" />
  <img src="https://img.shields.io/badge/Standards-ISO_%C2%B7_IETF_%C2%B7_NIST-8B5CF6?style=flat" alt="Standards Governed" />
  <img src="https://img.shields.io/badge/Agentic-Code_Puppy_%2B_Pax_Plugin-F59E0B?style=flat" alt="Code Puppy + Pax Plugin" />
</p>

</div>

Formal **and** empirical claim verification for Code Puppy and **Tanukura · Bento** (Playbook 08 §5).

| Track | What it does | Honest limits |
| :--- | :--- | :--- |
| **A. Lean 4 Challenge/Solution** | Proves the Solution states the frozen Challenge theorem verbatim (binders + type), rejects `sorry`, custom `axiom`, `native_decide`, `unsafe`, `implemented_by`, `extern`, `ofReduceBool`, and audits `#print axioms` against `propext` / `Classical.choice` / `Quot.sound`. | `VERIFIED_FORMAL` is only issued when a `lean` executable actually ran the kernel. Without Lean the best verdict is `STATIC_ONLY_UNVERIFIED`. |
| **B. Numerical sandbox** | Seeded, deterministic evaluation of declarative claims by a whitelisted AST interpreter with exact rational `rank`/`det`. | Paper-supplied code is never executed; SmolVM isolation (`vm-vanguard`) is not required because nothing untrusted runs. |
| **Premise flags** | Surfaces assumptions / counterfactual / conjectural hypotheses (e.g. `ω_k < 9/4`). | Pattern based; a human must still read the flagged lines. |
| **Audit card** | 4-panel PNG: theorem DAG, axiom footprint, convergence, provenance. | Pillow default font. |
| **Receipt** | `ScienceVerificationReceipt` core + Playbook 08 predicate, optional EdDSA JWS (`pip install axiom-arbiter[receipts]`). | |

```bash
axiom-arbiter compare Challenge.lean Solution.lean       # exit 0 formal, 3 static-only, 1 rejected
axiom-arbiter numeric spec.json
axiom-arbiter verify Challenge.lean Solution.lean --numeric spec.json --paper paper.md --card card.png
```

Numeric spec:

```json
{"seed": 7, "trials": 500,
 "vars": {"A": {"dist": "matrix", "rows": 3, "cols": 3, "lo": -2, "hi": 2}},
 "assert": "rank(matmul(A, A)) <= rank(A)"}
```

---

## License

Copyright (C) 2026 Tanukura. Released under the **MIT License (`MIT`)**. See [`LICENSE`](LICENSE).
