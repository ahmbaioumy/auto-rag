# Auto-RAG v6 review kit

This bundle contains the **complete non-Git v5.6 source kit**, the separate versioned `business_formula_library` reference package, and the v6 reviewed design/requirements/proof updates under `CX_Knowledge_Assistant_Build_Kit/`.

**For an AI coding agent, open this bundle’s `CLAUDE.md` first**, then `CX_Knowledge_Assistant_Build_Kit/CLAUDE.md`. The bundle entrypoint routes to the governing kit instructions and current owner decisions. Then start with the kit README and the v6 traceability, architecture, research, and proof documents below.

Product boundary: Auto-RAG is a local connector between user-supplied interchangeable models, an independent company knowledge layer, and existing databases/files. Models get no DB credentials; reads are mediated, read-only and permission-filtered. No training, forced migration or source writes. Q26b adds live freshness checks for “latest.”

Start here:

1. `CX_Knowledge_Assistant_Build_Kit/README.md`
2. `CX_Knowledge_Assistant_Build_Kit/docs/V6_REQUIREMENTS_TRACEABILITY.md`
3. `CX_Knowledge_Assistant_Build_Kit/docs/V6_ARCHITECTURE_AND_RESEARCH.md`
4. `CX_Knowledge_Assistant_Build_Kit/docs/V6_CONTRADICTION_AND_GAP_REGISTER.md`
5. `CX_Knowledge_Assistant_Build_Kit/docs/V6_SKILL_INVOCATION_MATRIX.md`
6. `CX_Knowledge_Assistant_Build_Kit/docs/V6_PROOF_RESULTS.md`
7. `CX_Knowledge_Assistant_Build_Kit/docs/V6_RESEARCH_REGISTER.md`
8. `CX_Knowledge_Assistant_Build_Kit/docs/V6_INDEPENDENT_REVIEW.md`

Validation command (Python standard library only; no product engine):

```powershell
py -I CX_Knowledge_Assistant_Build_Kit/poc/v6_validation/validate_fixtures.py
py -I CX_Knowledge_Assistant_Build_Kit/poc/v6_validation/check_bundle_integrity.py
```

The bundle intentionally omits `.git`. Existing source files and history under the kit are preserved; new v6 docs explicitly mark current choices as proposals/review artifacts and preserve historic requirements rather than silently rewriting history. No installer or application runtime is supplied by the original v5.6 archive.

Version: `v6.0.0-review.1`  
Package date: `2026-12-13`  
Original archive SHA-256: `F2F539AA287AD501BC6E1FBDE442F76E20B7EBBDD242DFD04B704E81B61118AA`
