# CI Stamp — Gate Branch CI

- **Date:** 2026-12-22
- **Owner approval:** `"Yes, use GitHub"` (relayed by top PM, 2026-12-22)
- **Repository visibility:** **PUBLIC** since 2026-12-22 (owner decision — NOT private). Everything pushed is readable by anyone and cannot be taken back.
- **Branch policy:** Push only `ci/**` snapshot branches (never `master`/`main`, never force-push). Each gate branch publishes a single snapshot commit on top of `origin/<ci-branch>` or `origin/master` with `PROJECT_HQ/**` kept exactly as in `origin/master`.
- **Pre-push gate:** `scripts/ci/prepush_check.sh` MUST pass before EVERY push (enforced by `scripts/ci/push_gate_branch.sh` and recommended via local `.git/hooks/pre-push`).
  - Scans unpushed commit patches (added lines only) for private key headers, credential assignments (exact file+value allow-list in external untracked `AUTORAG_ALLOWED_SECRETS`, default `C:\Users\lenovo\.autorag-ci\allowed_test_secrets.txt`), cloud/VCS credential prefixes, e-mail addresses (except `example.com/.org/.net`, `*.invalid`, `*.local`, `*.test`, `noreply@anthropic.com`, `git@github.com`), sealed corpus names, and private names loaded from external untracked `AUTORAG_PRIVATE_NAMES` (default `C:\Users\lenovo\.autorag-ci\private_names.txt`).
  - Blocks `run-*` folders, `.tmp`, sealed folders, binaries (`.sqlite`, `.gguf`, `.onnx`, `.whl`), `auth.json`, `.env`, and `sql_test_fixture_state`.
- **Artifacts:** `actions/upload-artifact` is **dropped**. Results are printed to the job log and `$GITHUB_STEP_SUMMARY` only.
- **Workflow permissions:** `contents: read`; zero `secrets.`; SHA-pinned actions matching `.github/workflows/g1-ci.yml`; hash-pinned `autorag/requirements-ci.txt`.
- **Stays on PC (`ci/pc_only.txt`):** live SQL, real model, standard-user-rights tests, and (until the trial) worker launch/AppContainer, Windows lifecycle, and real vault tests.
- **Timing-sensitive files on GitHub:** early **signal** only (marked `signal` in summary); never raise a time limit.
- **Budget:** track raw rounded-up minutes per job via `$GITHUB_STEP_SUMMARY` and `scripts/ci/count_minutes.md` against the owner's 600 real-minute/month cap.
