# Standard Brief Templates (PM Decision, 2026-12-15)

Binding brief patterns for all work orders (adapted from the superpowers and mattpocock skills — patterns only, no copied text). Linked from [README.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/README.md) and [14_AI_TEAM_ROSTER.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/14_AI_TEAM_ROSTER.md).

---

## 1. PLAN FORMAT (adapted from superpowers "writing-plans")

Every work-order plan is a list of small, verifiable steps with a shared header:

```markdown
### Plan Header — <WO-ID>
- **Tier:** <Tiny | Tier-S | Tier-F>
- **Kit Sources:** <exact paths, each marked ALLOWED or RESTRICTED (condition met); zero HISTORICAL>
- **Required Skills:** <kit + installed* skills to read before editing>
- **OWN-10 / OWN-19 Checks:** <zero hard-coded operational values; standard-user single_pc only during POC>
- **Rollback:** <exact revert commit / backup restore steps>

### Step N — <Short Imperative Title>
- **Files:** <exact file paths to create or modify>
- **Test First:** <exact test file/case to write before implementation (code tasks G1+)>
- **Proof Command:** `<exact command>`
- **Expected Output:** <specific passing assertion / line pattern>
- **Done Criterion:** <objective observable condition>
- **Commit:** <one local commit per step, e.g., `wo-<id>-step-N`>
```

---

## 2. DONE-PROOF RULE (adapted from "verification-before-completion")

- Never claim a step, test, or check is **"done"** or **"passing"** from memory, prior runs, or assumptions.
- Run the exact proof command **fresh** in the current session after the final edit and **quote its real output**.
- **Enforcement:** Any claim without quoted fresh command output is treated as **not done**; auditors drop unsupported claims immediately.

---

## 3. TESTS FIRST (adapted from "tdd" — Mandatory for Code Tasks G1+)

Every code task from gate **G1** onward follows strict Red → Green → Refactor:

1. **Red:** Write a failing test covering the target behavior; run it and capture the **failing (red)** output.
2. **Green:** Write the minimal production code required to make the test pass; re-run and capture the **passing (green)** output.
3. **Refactor:** Clean up duplication or structure while keeping all tests **green**; re-run to confirm.
4. **Report:** Include both the quoted **red** (before fix) and **green** (after fix/refactor) outputs in the worker report.
