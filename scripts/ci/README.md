# Gate Branch CI Scripts

## `prepush_check.sh <ci-branch>`
Runs all public-repo safety checks before pushing a `ci/**` snapshot branch:
1. Refuses `master`/`main`, anything not matching `ci/*`, and empty commit ranges.
2. Uses `origin/<branch>` as base if it exists, otherwise `origin/master`.
3. Blocks forbidden paths (case-insensitive, includes merge commits `-m`): sealed folders, `run-*` folders, `.tmp`, `*.sqlite*`, `*.db`, `.gguf`, `.onnx`, `.whl`, `auth.json`, `.env`, `.env.*`, `settings.local.json`, `sql_test_fixture_state` (bare paths are scanned).
4. Scans added lines (`git log -p --no-color -m BASE..BRANCH`) for:
   - Private key headers, credential/key/auth assignments, and cloud/VCS credential prefixes (exempting ONLY exact `file<TAB>substring` entries in external untracked `$AUTORAG_ALLOWED_SECRETS`, default `C:\Users\lenovo\.autorag-ci\allowed_test_secrets.txt`).
   - E-mail addresses (exempting domains `example.com`, `example.org`, `example.net`, `*.invalid`, `*.local`, `*.test`, exact `noreply@anthropic.com`, and exact `git@github.com`; decorators like `@pytest.mark` do not match).
   - Sealed corpus names (regex constructed dynamically so the script never matches itself).
   - Private names from the **external untracked file** `$AUTORAG_PRIVATE_NAMES` (default `C:\Users\lenovo\.autorag-ci\private_names.txt`; missing or empty file fails closed).

## Adding a company/customer name later
When a new company or customer name is identified later:
1. Append it (one name per line, never committed to the repo) to `C:\Users\lenovo\.autorag-ci\private_names.txt` (or `$AUTORAG_PRIVATE_NAMES`).
2. **Rescan everything already pushed once** across every pushed `ci/**` branch:
   ```bash
   for b in $(git for-each-ref --format='%(refname:short)' refs/remotes/origin/ci/); do
     echo "=== Rescanning $b ==="
     git grep -n -I -iF -f "$AUTORAG_PRIVATE_NAMES" "$b" || { rc=$?; [[ $rc -eq 1 ]] && echo "OK" || exit "$rc"; }
   done
   ```
   (Remember: the repo is **PUBLIC**, so if anything matches an already-pushed branch, notify the owner immediately.)

## `push_gate_branch.sh [--push] <gate-branch> <ci-branch> <files...>`
Creates a **single snapshot commit** whose only parent is a freshly fetched (`git fetch --prune`) `origin/master`, in a temporary worktree. If `ci/<name>` already exists on the remote (`git ls-remote`), the next free `ci/<name>-2`, `-3`, ... is used (never a force-push). `--push` refuses to run while any `AUTORAG_PRIVATE_*`, `AUTORAG_ALLOWED_*` or `AUTORAG_CI_*` override is set, and pushes exactly `<snapshot sha>:refs/heads/<ci-branch>`; a failed run leaves no local `ci/*` ref. The gate worktree is never touched. The snapshot tree is:
- Tree = `<gate-branch>` with `PROJECT_HQ/**` kept exactly as in `origin/master`, plus `ci-setup` files (`.github/workflows`, `ci/`, `scripts/ci`, `.gitattributes`), plus `ci/files.txt`.
- Stops if the gate branch itself modified any of those CI files relative to `origin/master`.
- Reports `NEEDS_PROJECT_HQ: <path>` if listed test files or `autorag/` reference a `PROJECT_HQ` path that differs from `origin/master`.
- Runs `prepush_check.sh` on that single snapshot commit; stops on any finding.
- Prints `READY <ci-branch> <snapshot sha> from <gate sha>`. Pushes (without force) **only** when `--push` is explicitly passed.
