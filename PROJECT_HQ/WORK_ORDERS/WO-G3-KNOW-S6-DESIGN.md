# WO-G3-KNOW S6 design (Big step: live proof run + evidence)

Status: PM-APPROVED 2026-12-19 (OWN-20 / OWN-23). Parts: (A) scout design draft, (B) plan challenge amendments (GPT Astra), (C) PM acceptance. Where B conflicts with A, B wins.

**PM acceptance line:** Opus PM accepts ALL 10 amendments of part B verbatim; the "Exact amendment" text of each finding is binding for the S6 worker and auditors.

---

## Part A - scout design (source: run-G3-S6-scout2/final.txt, verbatim)

# S6 reuse scout and design draft (read-only; nothing run, edited or staged)

## 1. REUSE: what already does each S6 step

Everything below is stdlib plus existing modules. No new dependency is needed.

| S6 step | Call this | Notes |
|---|---|---|
| Build the fixture DB | `g3_fixture.build_g3_sqlite(path)` `testsupport/g3_fixture.py:255` | Only needed for the metric part. Gen1 doesn't need it, because the snapshot is already committed. |
| Fixture snapshot | `discovery.read_snapshot(text)` `engine/discovery.py:153` on `tests/fixtures/g3/fixture_snapshot.json` | Same call as `test_g3_import.py:_snap`. |
| Config with hidden tables | `g3_fixture.g3_scan_config(svc)` `g3_fixture.py:288` | Hides `store_costs` and `account_users`. |
| Gen1 items (fixture snapshot, neutral pack, WFM pack, dated items) | `knowledge_import.import_knowledge(config, config_service, snapshot, snapshot_label, pack_dirs=[NEUTRAL, WFM], item_files=[DATED], dimensions)` `knowledge_import.py:541-553` | Calling pattern is `test_g3_import.py:56-62` (`_run`). The WFM path is `test_core_purity.PACKS_DIR / "contact_center_wfm"` (`test_g3_import.py:31`). The `dimensions` set comes from `field_map.yaml`. Some WFM formulas are rejected by design (`test_g3_import.py:226-239`), so record the rejection list and counts; they are not a failure. |
| Gen2 with a changed definition and an injected conflict | Same call with `item_sections=("items","rebuild_items")` (`knowledge_import.py:552`, used at `test_g3_import.py:333`) | This pulls in `iadm_sys`, the KNW-ADM-001 conflict. `publish_items` runs `carry_admin_items` and `mark_admin_conflicts` itself (`knowledge_store.py:726-740`). For the changed definition, copy the neutral pack to a temp folder and edit one formula (see §2 G1). |
| Store, publish, read, rollback, GC | `ks.StoreSettings(...)` `knowledge_store.py:101`; `ks.KnowledgeStore(settings)` `:243`; `publish_items` `:717`; `reader()` `:906`; `reader_for(gen)` `:913`; `rollback()` `:1013`; `activate()` `:1040`; `gc()` `:1072` | Settings literal as in `test_g3_store.py:56-65` (versions_to_keep=3, and so on). An absolute `store_folder` is allowed. |
| Re-verify | `verify_generation(g)` `:683`; `verify_audit_chain()` `:352`; `audit_events()` `:341`; `active_generation()` `:404`; `generation_ids()` `:411`; `watermarks(g)` `:418` | |
| Crash-inject | `store.kill_hook` (`:258`) raising `ks.SimulatedKill(step)` (`:93`). Steps are `ks._STEP_LOCK..._STEP_RELEASED` (`:60-65`, 1..6). Follow the sequence in `test_g3_store.py:265-330`: publish gen1, then publish gen2 under the kill hook, then for steps 1-5 write a stale lock, build a new store and call `recover()` (`:1109`). | The proof has to copy this sequence. `_dead_marker` (`test_g3_store.py:114`) is test-private: it spawns and kills a child process, then returns `{pid, create_time, boot_time}`. For real-kill variants, use the subprocess snippets at `test_g3_store.py:574`, `:1408` and `:1421`. |
| Resolve and evaluate | `kr.resolve(subject, scope, as_of, reader, ResolveSettings.from_config())` `knowledge_resolve.py:139`; `kr.render_message(out, hidden_names=)` `:316`; `kr.item_statuses` `:258`; `mg.plan_metric` / `mg.plan_resolved` | The whole nine-case metric run already exists as `prove_g3_knowledge.run_metric_cases` (`prove_g3_knowledge.py:66-156`). It currently reads items from `g3_metric_model.load_items()` (`g3_metric_model.py:66`). The S6 lifecycle can pass a published-generation reader instead, which is the same `read_items()` protocol (`knowledge_resolve.py:47`). |
| Oracle comparison | `g3_oracle.resolve_items` `g3_oracle.py:31`; `g3_oracle.resolve` `:85`; `load_fixture` `:22`; `calculate` `:128` | Read only. The proof compares product against oracle against `answer_key.yaml`, like `prove_g3_knowledge.py:67`. |
| Import the live G2 snapshot | The file is a wrapper `{version, structure, relationships}`. `structure` has no `schema_version` and no hash; `discovery.read_snapshot` handles this (version 1, hash computed). `relationships` is a `JoinEvidence` dict (`join_evidence.py:88`), and `JoinEvidence.model_validate(d["relationships"])` loads it. Then `import_knowledge(snapshot=..., relationships=..., snapshot_label="g2_live_discovery_snapshot.json")`. | The live config needs `excluded_tables=["ops_scratch"]` and `auth.users_table="app_users"` (G2-EVIDENCE §1). Build it with `cfg.model_copy(update=...)` exactly like `g3_scan_config` (`g3_fixture.py:288-297`). The live file has 961 edges with these labels (trust_level, accepted): `rejected` False 783; `corroboration_needed` False 163; `verified-proof` True 8; `inferred` False 5; `ambiguous` False 2. |
| Labels preserved | `_edge_item` (`knowledge_import.py:342-390`) stores `trust_level=km.map_trust(...)`, `usable = accepted and ...`, and `content.accepted`. | The proof recomputes the expected counts from the raw JSON, leaving out edges that touch hidden tables (skipped at `:342`), and compares the multiset. It should also assert `usable==True` count equals accepted-and-visible count. |
| Knowledge report HTML | `knowledge_report.write_report(items, folder, hidden_names=, file_name=, as_of=, generation=)` `knowledge_report.py:204`; `render_report` `:196` | Writes LF-only, via `.part` then `os.replace`. Hidden names come from `ki.hidden_names(config, snapshot)` (`knowledge_import.py:154`) or `ImportResult.hidden_names`. **Always pass `as_of`** (see §4). |
| Manifests | Each generation's `v00N/manifest.json` is written by the store (`canonical_json`, sorted, sha256 per file). | Copy it as evidence. Re-verify with `verify_generation`. |
| Hashing and paths | `hashlib` (stdlib), `km.sha256_hex`, `km.canonical_json` (`knowledge_model.py:191`), `autorag.proofs._paths.display_path` (`_paths.py:10`) | `ks._sha256_file` (`:211`) is private. Re-implement three lines in the proof. |
| Socket guard | `g3_netguard.sockets_blocked()` `g3_netguard.py:20`, already used at `prove_g3_knowledge.py:160` | |
| Evidence-writing pattern | `prove_g3_knowledge.main/build_report` `:159-192` (`json.dumps(sort_keys=True, indent=2)` plus `"\n"`); how G2 wrote `G2-EVIDENCE.md`: hand-written sections 1-11 (see §3) | |

## 2. GAPS: new glue (keep it minimal)

All of it goes in `prove_g3_knowledge.py` (and test helpers). No engine change except the two minors in §5.

**G1. Gen1/gen2 builder with a changed definition.**
```python
def _pack_copy(tmp: Path) -> Path:                      # changed definition, not on disk in the repo
    dst = tmp / "neutral_pack2"; shutil.copytree(PACK, dst)
    f = dst / "definitions.yaml"; t = f.read_text("utf-8")
    assert "NET_SALES = sales_amount - returns_amount" in t   # fail loudly if the fixture moved
    f.write_text(t.replace("NET_SALES = sales_amount - returns_amount",
                           "NET_SALES = sales_amount - returns_amount - returns_amount"), "utf-8", newline="\n")
    return dst
imp1 = ki.import_knowledge(config=cfg, config_service=svc, snapshot=snap, snapshot_label="fixture_snapshot.json",
                           pack_dirs=[PACK, WFM], item_files=[DATED], dimensions=dims)
imp2 = ki.import_knowledge(..., pack_dirs=[_pack_copy(tmp), WFM], item_sections=("items", "rebuild_items"))
r1 = store.publish_items(imp1.items, hidden_names=imp1.hidden_names)
r2 = store.publish_items(imp2.items, hidden_names=imp2.hidden_names)
```
The proof then asserts three things:
- The formula hash of `neutral_g3:NET_SALES` differs between gen1 and gen2 (G3-e).
- The `iadm_sys` item has `admin_conflict=True` in gen2.
- Resolving `adm_001` returns `iadm_a`, with `admin_conflict_ids==("iadm_sys",)`.

**G2. Crash-inject loop.** For each of the six steps, use a fresh temp store root.
```python
def crash_case(step, root):
    s = KnowledgeStore(settings(root)); s.publish_items(imp1.items, hidden_names=H)
    before = answers(s)                                   # dict subject -> (status, winner_ids, message)
    s.kill_hook = lambda n: (_ for _ in ()).throw(ks.SimulatedKill(n)) if n == step else None
    try: s.publish_items(imp2.items, hidden_names=H)
    except ks.SimulatedKill: pass
    s.kill_hook = None
    if step < 6: s.lock_path.write_text(json.dumps(dead_marker()))   # same trick as test_g3_store.py:306
    f = KnowledgeStore(settings(root)); rep = f.recover()
    gen = f.active_generation()
    return {"step": step, "active": gen, "manifest_ok": f.verify_generation(gen).ok,
            "audit_chain": f.verify_audit_chain(), "recovery": asdict(rep),
            "answers_equal_expected": answers(f) == (answers_gen2 if step == 6 else before)}
```
- With the commit order in A3, kill at step 6 happens after the meta commit, so gen2 is already active; kills 1-5 keep gen1.
- The second case must check that no `v002/` or `staging/` is left, via `rep.orphans_deleted` and `staging_dirs()`.
- Reuse `dead_marker()`: copy `test_g3_store.py:114-121`, or import it from the test module.
- Windows: run the six cases sequentially and wrap the temp dirs in `TemporaryDirectory(ignore_cleanup_errors=True)`.

**G3. Rollback and re-verify.**
```python
a2 = answers(store)                       # gen2 answers, via store.reader()
sw = store.rollback()                     # -> gen1
a1_after = answers(store)
assert a1_after == a1_before_bytes        # same json.dumps(sort_keys) of answers; hash both
assert store.verify_generation(1).ok and store.verify_generation(2).ok and store.verify_audit_chain()
store.activate(2)                         # KNW-ROLLFWD-001 roll-forward
```
Also add a tamper case on a **copy** of the store: flip one byte in `v002/items.json`, then `verify_generation(2).ok is False` and `rollback()` refuses or skips. Never tamper with the evidence folder itself.

**G4. Answer snapshot function `answers(store)`.**
- For each distinct subject in the answer key's resolve vectors plus the dated asks, call `kr.resolve` and take `(status, winner_ids, ignored_ids, admin_conflict_ids, render_message(...))`.
- Return a dict.
- Hash it with `km.sha256_hex(km.canonical_json(...))`.
- **Don't include item `version`, which is the gen id, in what's compared** across generations. Byte-equal rollback compares resolver output, not item JSON.

**G5. Vector and oracle matrix.**
```python
vectors = yaml.safe_load(KEY)["vectors"]; ask_items, rebuild, asks = oracle.load_fixture()
for vid in conf_vectors: out = kr.resolve(ask.subject, ask.scope, as_of, reader, settings)
    rows.append({"vector": vid, "product": normalise(out), "oracle": oracle.resolve(...), "key": vectors[vid]["result"], "pass": all_equal})
```
Property loops are already in pytest (`test_g3_resolve.py`). The proof only records the seed, taken from the test constant. G3-g count: `current_but_bad = sum(1 for r in rows if r.product.status=="resolved" and r.bad_reason)`.

**G6. Live-snapshot proof.**
- Import as in §1, publish to its own temp store and call `store.reader()`.
- Compute expected label counts from the raw JSON and assert they equal the stored `trust_level` and `usable` counts.
- For every distinct relation subject, call `kr.resolve(subject, {}, FIXED_DAY, reader, settings)`.
- Assert zero resolved winners with `usable=False`, `trust_level in (rejected)` or `traceable=False`.
- Record counts only.

**G7. Hidden-name scan.**
```python
names = ki.hidden_names(cfg, snap) | {"store_costs","account_users","cost_amount","login_name","valid_to"}   # fixture
for f in evidence_files + every file under each generation folder:   # bytes, .casefold(), also NFKC
    for n in names: hits += f_text.count(n.casefold())
out = {"names_checked": len(names), "files_scanned": N, "hits": hits}  # NEVER write the names
```
For live, build the name set from the live config and snapshot the same way (the 9 sensitive columns plus `app_users` and `ops_scratch`). Matching hidden names as whole words is deliberately not done here, so a short column name that hits inside a longer word will show as a hit. That is a false positive to resolve by hand, not to filter out silently.

**G8. Hash list.** Write `SHA256SUMS.txt` of every other evidence file (sorted, LF) and have `G3-EVIDENCE.md` quote it.

**G9. Determinism self-check.** Build gen1 twice in two roots and assert the `manifest.json` bytes are equal. Also render each report twice with the same arguments and assert the bytes are equal.

**G10. CLI shape.** `python -m autorag.proofs.prove_g3_knowledge --part {metrics,lifecycle,live,all}` with `--out-dir`. Split into parts for runtime (§4). `all` runs the three parts in sequence and writes one `proof_g3_knowledge.json` with a section per part. Keep the metrics section's existing keys so the saved `metrics` still matches (the RR-J3 proof check compares `metrics`).

## 3. EVIDENCE LIST

Proof commands use the staging Python. A lower model runs each as a RUN REQUEST.
```
set PYTHONPATH=<repo root>
autorag_staging\python\python.exe -m autorag.proofs.prove_g3_knowledge --part all
```

### Files S6 writes under `PROJECT_HQ\WORK_ORDERS\g3_evidence\`

| File | Content |
|---|---|
| `proof_g3_knowledge.json` | Sections `metrics` (exists), `lifecycle`, `crash_inject`, `rollback`, `live_import`, `vectors`, `hidden_scan`, `determinism`, `result`. No timestamp inside the compared fields (see §4). |
| `gen1_manifest.json`, `gen2_manifest.json`, `live_gen_manifest.json` | Verbatim copies of `manifest.json` from each generation folder. |
| `knowledge_report_gen1.html`, `knowledge_report_gen2.html`, `knowledge_report_live_g2.html` | `write_report(..., as_of=FIXED, generation=N)`. |
| `resolve_vectors.json` | One row per KNW-CONF/ADM/PROV/DIV vector: key, product, oracle, pass. |
| `crash_inject.json`, `rollback.json` | Per kill step: active generation, manifest ok, recovery counts, audit chain ok, answers hash. Rollback: answer hashes before and after, roll-forward, tamper refusal. These can be sections of the proof JSON instead; separate files are easier to quote. |
| `live_import_summary.json` | Edge counts per label (expected vs stored), usable count, hidden-edge skipped count, rejected-item count by code. Counts only. |
| `audit_chain_events.json` | Kind and rule id per event for each proof store. No timestamps or pids. |
| `pytest_g3.txt`, `kit_check.txt`, `bundle_check.txt`, `pip_freeze_diff.txt`, `full_pytest.txt` | Quoted output captured by the lower-model runner (G3-h/i). |
| `SHA256SUMS.txt` | Hash of every file above. |

### `PROJECT_HQ\WORK_ORDERS\G3-EVIDENCE.md`

Section layout copies G2-EVIDENCE.md: environment, commands run, evidence files, a gate table with columns Check | What | Result | Quoted output, then budget and review.

1. **Environment.** Standard user, no elevation. Staging Python, `PYTHONPATH`, sockets blocked, no SQL access, base commit.
2. **Commands run (exact).** The proof command plus the pytest commands below, with their exit codes.
3. **Evidence files.** The table above.
4. **Gate table G3-a..G3-i.**

| Row | Evidence (JSON section / file) | Proof command a lower model runs (as the runner) |
|---|---|---|
| G3-a items keep source, scope, dates, grain, authority, provenance | `lifecycle.fields_present` (per item: all present or `traceable=false`; counts for gen1, gen2, live). The report HTMLs show all fields. | `-m pytest -q autorag/tests/test_g3_model.py autorag/tests/test_g3_report.py`, plus the proof `--part lifecycle` |
| G3-b conflict tests | `resolve_vectors.json` (all KNW-CONF-001..015, ADM-001), plus seed and property-loop test names | `-m pytest -q autorag/tests/test_g3_resolve.py autorag/tests/test_g3_oracle.py` |
| G3-c grain and non-additivity | `metrics.cases` (the nine CORE-METRIC-02-G3 cases with SQL and statements_run) | `-m pytest -q autorag/tests/test_g3_metrics.py`, plus `--part metrics` |
| G3-d atomic build and rollback | `crash_inject`, `rollback` (including tamper refusal) | `-m pytest -q autorag/tests/test_g3_store.py`, plus `--part lifecycle` |
| G3-e formula and pack provenance | `lifecycle.provenance`: KNW-PROV-001 item's input hashes equal `sha256(definitions.yaml bytes)` computed in the proof; NET_SALES formula hash gen1 != gen2; sqlglot version and dialect recorded | `-m pytest -q autorag/tests/test_g3_formula.py autorag/tests/test_g3_import.py autorag/tests/test_g3_model.py` |
| G3-f CORE-METRIC-01 kept, CORE-METRIC-02 G3 part | `metrics.cases[G3-09]` (kit value vs registry value) and the `note` listing what stays for G4 (EXPLAIN parity, NL route) | as G3-c |
| G3-g fail condition never met | `vectors.current_but_bad == 0`, `live_import.current_but_bad == 0`, loop seed and count | proof `--part all`; pytest as G3-b |
| G3-h OWN-10, P1, P2, OWN-19 | `hidden_scan` (zero hits), `sockets_blocked_while_running: true`, `model_adapter_modules_loaded: []`, `pip_freeze_diff.txt` empty | `-m pytest -q autorag/tests/test_literal_scan.py autorag/tests/test_core_purity.py`; `-m pip freeze` before and after, diffed |
| G3-i kit and repo checks | `kit_check.txt`, `bundle_check.txt`, `full_pytest.txt`, CI run id (S8) | A1 commands: `check_kit.py` → `KIT_CHECK_OK`; `build_v64_bundle.py --check` → `V64_CHECK_OK`; full `-m pytest -q` |

5. **Live G2 snapshot import:** label counts expected vs stored, hidden-edge skipped count, what was rejected and why (counts).
6. **Hidden-name scan:** counts only.
7. **Determinism:** the double-build manifest check.
8. **Carried minors folded in (§5), with their test names.**
9. **Budget:** wall time per proof part.
10. **Review and quota:** filled at S8.

## 4. RISKS

- **Hidden-name leaks**
  - The proof JSON, report HTML and manifests must not contain the names, but the proof's own failure messages and exception traces can. Catch exceptions in the proof and write only `ErrorClass` plus the fixed message id. Never `repr` an item or a `Rejection` built before redaction.
  - Temp-dir paths contain the Windows username. Use `display_path`, and never write absolute paths.
  - Copying `meta.sqlite` as evidence would include the audit rows with pids and timestamps. Don't copy it; export event kinds only.
  - The live scan name set must include the 9 sensitive columns. `ki.hidden_names(cfg, snap)` returns them. Don't hard-code them in the proof (OWN-10 / literal scan, and it would put names in the repo).
  - The scan has to run last, over the final bytes on disk, including the evidence markdown.
- **Nondeterminism**
  - `build_report` writes `"generated": now(...)` (`prove_g3_knowledge.py:166`), so a byte-equal check against a saved file fails. Keep `generated` only in an excluded `run_info` block, and compare everything else. The existing RR-J3 check compares only `metrics`, which is fine.
  - `render_report(as_of=None)` uses `date.today()` (`knowledge_report.py:200`), so always pass a fixed `as_of`.
  - The staging folder uses `uuid4` and `committed_at` uses `now`. Both live in `meta.sqlite` or are deleted, not in generation folders. `items.json` carries `version=gen_id` and is sorted, so manifests are deterministic. That is the claim to prove with the double build (G9).
  - JSON line endings: always `write_text(..., newline="\n")`. The report writer already does this. If `.gitattributes` has `eol` rules, SHA256SUMS can mismatch after checkout, so hash raw bytes right after writing and check the repo's autocrlf.
  - `sqlglot_version` is allowed in the proof (it's pinned).
- **Windows file locking**
  - After `SimulatedKill` the in-process lock file holds this PID. `recover()` only takes it over because the test writes a dead marker (`test_g3_store.py:306`). Without that step the new store waits `commit_lock_wait_sec` and refuses.
  - Close all sqlite handles before deleting temp dirs. Use `ignore_cleanup_errors=True`.
  - `os.replace` of the staging folder can raise `PermissionError` if antivirus holds it. The store already retries (`rename_retry_count`).
  - Never run two proof processes on the same store root.
- **Socket guard**
  - `sockets_blocked` patches `connect`, `create_connection` and `getaddrinfo` only. Everything here is file and sqlite, so it should be fine.
  - `ProcessProbe` uses `psutil` (no sockets). Don't import `model_adapter` anywhere in the proof (it is asserted empty at `prove_g3_knowledge.py:163`).
  - `ConfigService()` may read the OS keyring in some paths. It doesn't for these settings, but confirm that.
- **Runtime**
  - `test_g3_definition.py` took 205 s because of the redaction cost. The live import has about 961 edge items. The report and `render_message` call `redact_hidden` per item, over a name set of about 11 names. That could be slow, since each call builds the skeleton from scratch.
  - Time `render_report` on the live import first. Run it as its own part under a background run with a 10-minute cap (`--part live`).
  - The store tests have 6 kills × publishes, which is small, but the 50,000-row `core_metric_sales` build is already in the metrics part.
- **Literal scan and OWN-10**
  - `test_literal_scan.py` may scan `autorag/proofs`. Check whether the proofs are exempt. If not, the settings literals (`commit_lock_wait_sec=1`, ...) must come from `ConfigService` values or a small named constant block that the scan allows. This is the most likely surprise.
- **Oracle independence (A7)**
  - The oracle author doesn't build S6. The proof reads `answer_key.yaml` and `g3_oracle`, and the engine never does. Add a `test_engine_never_reads_the_answer_key` grep, like G2's four tests, if S6 touches product modules. Otherwise one grep over the engine for `answer_key` and `g3_oracle` is enough.

## 5. The two carried S5b minors

### Minor 1. The vacuous notes test: `autorag/tests/test_g3_metrics.py:636-641`

**Why it's vacuous.** `Decision.notes` are only set for allowed decisions with pre-aggregated join tables (`metric_guards.py:604`). `_refuse` and the resolver refusals have empty notes, so `for note in decision.notes:` never runs.

**Fix: replace the body with a test that has real notes, and guard it against vacuity.**
```python
def test_the_guards_own_notes_are_still_redacted(self) -> None:
    request = mg.Request(metric="Safe", formula="SUM(x)", join_tables=("store_costs",))
    bare = mg.plan_metric(_private_model(), request, dialect=_SQLITE)
    self.assertTrue(bare.allowed)
    self.assertEqual(bare.notes, ("pre_aggregated:store_costs",))      # the note exists and shows the name
    hidden = mg.plan_metric(_private_model(), request, dialect=_SQLITE, hidden_names=_HIDDEN)
    self.assertTrue(hidden.notes)                                      # never an empty loop
    for note in hidden.notes:
        self.assertNotIn("store_costs", note)
        self.assertEqual(note, "pre_aggregated:" + get_message("MSG-KRP-HIDDEN-FIELD"))
```
- I couldn't run this. Whether `join_tables=("store_costs",)` reaches the "down" route on `_private_model()` (`test_g3_metrics.py:538-545`, link `store_costs.f_id → f.id`) depends on the route code at `metric_guards.py:604`.
- **If it's refused, use the fallback:** test `_finish` (`metric_guards.py:546`) directly: `d = mg._finish(mg.Decision(True, notes=("pre_aggregated:store_costs",)), _HIDDEN)`, then assert as above. That path is deterministic.
- Also add `self.assertTrue(decision.notes)` to the original refusal case, or document that refusal notes are empty, so the same hole can't come back.
- `get_message` must be imported in that test file; check.

### Minor 2. Iota-mode over-redaction: `autorag/engine/knowledge_model.py:425` and `:447`

The S5b round-2 auditor found this (`run-G3-S5b-replan-aud2/final.txt`).

**Problem.** In keep_iota mode, a hidden name that starts or ends with U+0345 has an iota letter at its skeleton edge. `_edges_allow` (`:309`) then skips the ASCII-word boundary check at that edge. These stay visible in mode False but get redacted in mode True:
- `hidden="\u0345store_costs"`, `text="x\u0345store_costs"`
- `hidden="store_costs\u0345"`, `text="store_costs\u0345x"`

It's excess redaction, not a leak. Fix it by checking boundaries on the name's real edge, ignoring bare U+0345 characters at the ends.

**Fix.** At `:425` keep the spans, and trim bare iota from both ends of the name skeleton before the edge check.
```python
# :425
name_skeleton, name_flags, name_starts, _ = _skeleton(spelled, keep_iota)
...
# after keep_marks / views are settled, before the find loop:
bare = [keep_iota and not keep_marks and spelled[s] == _IOTA_SUBSCRIPT for s in name_starts]
lead = next((i for i, b in enumerate(bare) if not b), 0)                    # all-bare name: lead=0 (old behaviour)
trail = next((i for i, b in enumerate(reversed(bare)) if not b), 0)
core = slice(lead, len(name_skeleton) - trail)
...
# :445-447 inside the loop (before/after stay the "real neighbour" indexes):
before = previous[position + lead] if previous is not None else position + lead - 1
after = following[end - trail] if following is not None else end - trail
if _edges_allow((name_skeleton[core], name_flags[core]), (skeleton, flags), position + lead, before, after):
```
- When every character of the name is a bare iota, `next(..., 0)` gives lead and trail 0, so `core` is the whole name and behaviour is unchanged.
- `previous[position + lead]` is the nearest real index before that position, so the skipped leading iotas are ignored. `following[end - trail]` is the first real index at or after the trimmed end.
- Please re-check the off-by-one at `end - trail` on the first run. I haven't run it.
- Keep the span recorded in `pending` as `starts[position]` .. `stops[end-1]` (the full match, so the iota is still redacted).

**Tests.** Add to `test_g3_definition.py` next to `:1071`:
```python
def test_a_hidden_name_that_has_its_own_iota_mark_keeps_the_ascii_boundaries(self) -> None:
    for name, text in (("\u0345store_costs", "x\u0345store_costs"), ("store_costs\u0345", "store_costs\u0345x"),
                       ("\u0345store_costs", "_\u0345store_costs"), ("store_costs\u0345", "store_costs\u0345_")):
        with self.subTest(name=ascii(name), text=ascii(text)):
            self.assertEqual(self.hide(text, name), text)
    # controls: still hidden when it is a whole word, and the Greek mode is unchanged
    self.assertEqual(self.hide("a \u0345store_costs b", "\u0345store_costs"), "a " + self.placeholder + " b")
    self.assertEqual(self.hide("\u1fb3", "\u03b1\u03b9"), self.placeholder)  # name αι hides ᾳ
    self.assertEqual(self.hide("a \u0345store_costs", "store_costs"), "a \u0345" + self.placeholder)   # left-mark rule, auditor's RR-J1
    self.assertEqual(self.hide("a \u0345store_costs", "store_costs\u0345" if False else "\u0345"), ...)  # drop this line
```
Drop the last `if False` line. It is only there to show that the RR-J1 auditor controls also exist: `{"store_costs","\u0345"}` must still give `"a " + word`. Add that one as its own assertion.

Run `test_g3_definition.py` (about 205 s) in the background, plus the RR-J2 time-budget script, since the loop now does more per match. The change adds only list slices.

## Notes for the PM

- Because S6 runs `import_knowledge` over WFM plus the neutral pack, check one thing before approving the brief: the WFM pack and the neutral pack don't share item ids (`pack_id:name` should be unique). The store raises `MSG-KNW-50` on a duplicate id. I saw nothing that would make them clash.
- G3-g's "live proof" has no dated conflicts, because the live snapshot items have no dates. The live count therefore shows that unusable edges never resolve as current. It doesn't exercise A4 branches, which the fixture vectors do.
- I couldn't verify the `join_tables` route in minor 1 or the off-by-one in minor 2 without running code. Both have a stated fallback or re-check step.

---

## Part B - plan challenge amendments (source: run-G3-S6-planchal/final.txt, verbatim; the "Exact amendment" text is binding)

**BREAKS — amend the S6 brief before implementation.** Read-only review against HEAD `6ae4a67`; no project code executed, no edits, skills, or delegation. Findings do not depend on the parallel S5b implementation.

References below use `scout` for `PROJECT_HQ/WORK_ORDERS/run-G3-S6-scout2/final.txt`.

1. **BLOCKER — crash proof has the wrong commit boundary and does not kill the publisher.**  
   `scout:51–70`; `autorag/engine/knowledge_store.py:811–835`.

   Step 5 follows the committed metadata transaction. Both steps **5 and 6 must recover gen2**; steps 1–4 retain gen1. Raising `SimulatedKill` and replacing its lock marker with a dead process’s marker bypasses actual publisher death and lock recovery. Killing the unrelated `dead_marker()` child does not fix this. The proposed loop also omits A3’s concurrent-reader proof.

   **Exact amendment:** “Run six separate publisher processes, each blocked immediately after its designated A3 step. After an explicit readiness handshake, the parent forcibly terminates that publisher and confirms termination. Recover in a fresh process without editing locks or metadata. Expect active generations `[1,1,1,1,2,2]`. Require nonzero concurrent-reader observations, no mixed generation, verified manifests, valid audit chain, and step-specific staging/orphan cleanup. Simulated exceptions are supplemental only.”

2. **MAJOR — rollback can pass with the wrong definition; tamper and roll-forward scenarios are incorrect.**  
   `scout:72–87`; `autorag/engine/knowledge_resolve.py:77–91,316–320`; `autorag/engine/knowledge_store.py:1013–1037`.

   The answer projection retains IDs and messages but drops definitions, provenance, dates and other result fields. Successful resolutions render `""`; an unchanged winner ID with changed content therefore passes. Keying by distinct subject can also overwrite different scope/date asks.

   Tampering with active v002 and calling `rollback()` can legitimately succeed to intact v001. Calling `activate(2)` does not prove B1/C6’s next-build numbering.

   **Exact amendment:** “Compare canonical UTF-8 bytes of complete resolver answers for every `(subject, scope, as_of)` ask before gen2 and after rollback, including winning content and provenance. Retain generation fields when comparing gen1 with restored gen1. Require an observable gen1/gen2 difference. Separately test corrupt-active read/recovery refusal, corrupt rollback-candidate skipping, and no-valid-candidate refusal with active unchanged. After rollback, publish changed input and require v003 while v002 remains intact.”

3. **MAJOR — hidden-name scan misses encoded and Unicode leaks and has no complete finalization protocol.**  
   `scout:104–113,171–176`; `autorag/engine/knowledge_model.py:400–408`.

   NFKC/casefold substring matching misses an inserted zero-width character, HTML `store&#95;costs`, and JSON `"store\u005fcosts"`. Scanning contents alone misses a hidden name in a filename. S5b’s supported spellings extend beyond NFKC/casefold. Deriving the entire forbidden set through the importer’s own helper also shares a possible omission with the implementation.

   Writing scan results, checksums or captured logs after the “last” scan leaves unscanned output.

   **Exact amendment:** “Independently enumerate forbidden identifiers from fixture declarations and live snapshot/config inputs in memory, and reconcile against the importer’s set. Scan relative filenames, raw contents, parsed JSON strings, decoded HTML text/attributes, and independently checked S5b spelling variants. Include reports, markdown, manifests, checksum filenames, logs and generation files. Exercise synthetic planted leaks in each representation. Never emit matched identifiers, snippets or unsanitized failure paths. Finalize evidence and checksums, then perform a read-only final scan; any subsequent write invalidates that scan.”

   Also explicitly verify **B8 first-reference ordering**, absence of stored name-to-ID mappings, and exclusion of hidden-object view definitions. Zero textual hits alone does not establish these.

4. **MAJOR — live label preservation is aggregate-only and uses the wrong stored vocabulary.**  
   `scout:19–20,97–102`; `autorag/engine/knowledge_import.py:345–386`; `autorag/engine/knowledge_model.py:24–38`.

   Swapping labels between two edges preserves every count. Stored labels are `verified`, `inferred`, `low`, `conflicting`, `not_usable`; checking for stored `rejected` is ineffective. Accepted edges touching sensitive columns remain stored but unusable, so accepted-and-visible-table counts are insufficient. A resolver that refuses everything also satisfies “zero bad winners.”

   **Exact amendment:** “Before emitting aggregate counts, compare every input edge with its stored counterpart in memory using an independently specified D10 mapping. Verify `accepted`, endpoint identity, hidden-table exclusion and sensitive-column treatment. Expected usability is accepted AND permitted trust AND no hidden endpoint reference. Reconcile imported/skipped/rejected totals with all input edges. Check every returned winner against that independent eligibility set and require positive resolution controls where independently expected. Persist counts only.”

5. **MAJOR — product/oracle/key comparison is incomplete and generation-blind.**  
   `scout:17–18,89–95,198–199`; `autorag/proofs/prove_g3_knowledge.py:66–70,149–154`; `autorag/testsupport/g3_oracle.py:85–87`.

   Existing metric proof compares product execution with expected values but does not run the independent oracle. Case 09 records `key_value` without including it in its pass condition. `oracle.resolve()` always loads fixture rebuild items, so using it indiscriminately for gen1 gives the wrong expected lifecycle state. Reading metrics directly from fixture items can remain green while publication is broken.

   **Exact amendment:** “Execute metric plans using published-generation items. Run independent oracle SQL on the same synthetic data and compare product, oracle and key wherever applicable, including CORE-METRIC-01. Give lifecycle oracle calls the correct independently constructed input set for each generation; do not modify the frozen key to fit gen2. Validate exact expected case IDs and counts. Keep all expected data outside product calls. Record A7/B7 author/commit/hash lineage and verify direct and transitive engine dependencies cannot load oracle/key material; a two-string grep alone is insufficient.”

6. **MAJOR — several gate results can be vacuous or insufficiently evidenced.**  
   `scout:95,152–160`; plan `§6`, `A11`, `B6`, `C1–C8`.

   Empty rows produce zero bad-current results. Marking every imported item untraceable satisfies the proposed field predicate. Checking only one definition-file hash does not prove snapshot and plugin provenance. Writing a seed is not evidence that property loops ran.

   **Exact amendment:** “Define an expected assertion inventory and make missing, skipped, empty or timed-out checks fail the aggregate result. Bind every check to the tested revision, command, exit code and artifact. Verify report item coverage and expected field values, expected traceability classifications and positive usable controls. Trace representative resolved answers through snapshot, pack and plugin hashes, with explicit non-applicability where appropriate. Record executed property-loop counts and seeds. Attach evidence for applicable B/C amendments, including C1 formula outcomes, C2 division, C3 locks, C4 scope/date, C5 admin preservation, C6 numbering, C7 authority and C8 hash semantics.”

   Existing unit-test output is legitimate where the plan explicitly requires it; the defect is claiming execution from test names or counters alone.

7. **MAJOR — evidence hashes are not stable across checkout.**  
   `scout:113–115,178–181`; `.gitattributes:10–17`.

   `core.autocrlf=true`; existing LF rules cover G3 fixtures but **not G3 evidence**. Hashing freshly written LF bytes can pass locally and fail after checkout. Rendering twice from the same in-memory input does not test the full import/build path.

   **Exact amendment:** “Apply explicit byte-preservation/LF attributes to every hashed G3 artifact and define BOM/encoding policy. Verify checksums after a fresh checkout. Independently rebuild each intended deterministic scenario in separate roots and compare generation payloads, manifests and reports. Enumerate permitted volatile fields; do not silently exclude additional fields after a mismatch. Define a non-circular checksum scope for markdown, checksum file and scan attestations.”

8. **MAJOR — G3-h overstates scanner and offline coverage.**  
   `scout:159,188–199`; `autorag/tests/test_literal_scan.py:13,483–486`; `autorag/testsupport/g3_netguard.py:20–26`.

   The literal scanner scans **only `autorag/engine`**, so green output says nothing about new `autorag/proofs` literals. A parent Python socket patch does not protect spawned interpreters or establish that native SQL clients were never invoked. A hardcoded `sockets_blocked_while_running: true` is not evidence.

   **Exact amendment:** “Explicitly scan changed proof files for applicable OWN-10 rules; document narrow fixture constants without blanket exemptions. Load operational settings through configuration. Install and verify offline guards in every proof process before relevant work, forbid SQL Server/discovery connection entry points, and allow only local fixture/store SQLite activity. Record actual guard activation, standard-user execution and before/after dependency inventories. Claim only the test scope actually protected.”

9. **MINOR — carried notes fix can remain detached from the public path.**  
   `scout:209–222`.

   Directly calling private `_finish` proves helper behavior even if `plan_metric` stops invoking it. Adding `assertTrue(decision.notes)` to a refusal whose contract has empty notes creates an invalid expectation.

   **Exact amendment:** “After S5b settles, construct an allowed public-API case that demonstrably emits notes; assert nonempty notes and redaction. A private-helper test may supplement it. Preserve the documented empty-note refusal behavior. Reconcile with the parallel fix before editing shared files.”

10. **MINOR — iota fix needs broader boundary and runtime acceptance criteria.**  
    `scout:235–271`.

    The proposed trimming is plausible from inspection, but its unexecuted examples do not cover both edges together, repeated/all-bare marks, or all neighbor classes. The live ten-minute cap also lacks an explicit failure outcome.

    **Exact amendment:** “Remove placeholder assertions. Cover leading, trailing and both-edge bare iotas; repeated/all-bare names; ASCII letter/digit/underscore neighbors; start/end positions; Greek decomposition and existing multi-name controls. Preserve full matched-span removal. Run the full definition suite and RR-J2 budget check. Time live import, publish, resolve, render and scan separately; exceeding the live cap yields incomplete/FAIL, never omitted evidence or PASS.”

**Gate disposition**

| Gate | Design judgment |
|---|---|
| G3-a | BREAKS: field presence lacks value/coverage and non-vacuity checks. |
| G3-b | Conditional: actual quoted tests are valid; lifecycle oracle inputs need correction. |
| G3-c | Partial: real plan execution exists; published-generation and oracle comparisons need completion. |
| G3-d | BREAKS: crash boundary, real kills, rollback and tamper scenarios. |
| G3-e | BREAKS: incomplete provenance chain and answer linkage. |
| G3-f | Partial: preserve execution and require key/oracle equality; G4 exclusions are correctly retained. |
| G3-g | BREAKS: zero counters can pass without sufficient successful/negative controls. |
| G3-h | BREAKS: scanner, hidden-output and process guard coverage. |
| G3-i | **Pending S8**: local checks cannot establish CI green on the pushed head. |

**RUN REQUESTS — none executed**

1. Amended six-process crash matrix on Windows/NTFS, concurrent-reader observations, rollback byte comparison and separate tamper cases.
2. Product/oracle/key matrix through published generations, with exact case inventory and executed property-loop evidence.
3. Live import with per-edge reconciliation, positive/negative resolution controls and phase timings under the ten-minute cap.
4. Scanner self-checks using synthetic Unicode, HTML, JSON and filename leaks; final evidence scan and checksum verification after fresh checkout.
5. Public-path notes regression, full `test_g3_definition.py`, and existing RR-J2 runtime check after S5b settles.
6. Required G3 suites, explicit proof literal scan, core purity, dependency diff, kit check, bundle `--check`, and full pytest on the final reviewed revision. CI/push remains S8 work.

---

## Part C - PM acceptance

PM acceptance (2026-12-19): all 10 amendments accepted verbatim; amendment text wins over part A. Worker must not start code before this file is committed as `wo-g3-know-step-6-design`.
