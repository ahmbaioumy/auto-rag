# Auto-RAG Session Entrypoint

**Start every session by reading [PROJECT_HQ/README.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/README.md).**

## Core Rules
- **Manager delegates:** PM/Orchestrator scopes work orders and never codes or self-votes; only 1 authorized worker edits files per task.
- **Reuse first:** Every work order starts from `REUSE_MAP.md`; new code is thin glue or one of the 6 must-be-written components.
- **Kit policy:** Build only from `ALLOWED` kit files (or `RESTRICTED` with condition met); never build from `HISTORICAL` files; back up before kit edits.
- **Skills per brief:** Every brief names required kit + installed skills; workers read `SKILL.md` and report steps applied; auditors verify.
- **Core first:** Domain-agnostic core engine (P2) and design contracts (`WO-K2`) come before use-case work.
- **Owner boundary:** Owner is final judge of correctness/definitions; escalate only target/end-state changes to the owner.
- **Offline & safety:** 100% offline at runtime (P1); never run `build_golden.py`, `run_core_harness.py`, or `build_v64_bundle.py` (without `--check`).
