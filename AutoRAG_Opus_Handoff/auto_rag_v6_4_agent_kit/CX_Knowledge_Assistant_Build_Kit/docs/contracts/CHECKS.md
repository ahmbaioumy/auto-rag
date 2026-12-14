# Contracts Acceptance Checks (`WO-K2` Deliverable 8, Fix Round 2)

**Status:** Read-only, docs-only verification commands (run from `CX_Knowledge_Assistant_Build_Kit/`).
**Rule:** Never run `build_golden.py`, `run_core_harness.py`, or `build_v64_bundle.py` (bundle checks use `--check` only).

---

## Check 1: Traceability Completeness & Per-Gap Category Verification (`B1–B3`, `M1–M11`, `N1`)

Verifies all 15 gaps appear in `docs/contracts/TRACEABILITY.md`, each has `>= 1` positive, `>= 1` negative, and `>= 1` adversarial test ID, AND every referenced test ID's defined category in its contract matches the column.

```powershell
python -c "import re, pathlib; files=['SEMANTIC_CONTRACT.md','ACCESS_CONTRACT.md','PUBLICATION_CONTRACT.md','OFFLINE_RUNTIME_CONTRACT.md','ENFORCEMENT.md']; vpat=re.compile(r'^\|\s*\x60([A-Z]+-[A-Z0-9]+-\d+)\x60\s*\|\s*(positive|negative|adversarial)\s*\|', re.M); cat_map={m[0]:m[1] for fn in files for m in vpat.findall(pathlib.Path('docs/contracts/'+fn).read_text(encoding='utf-8'))}; txt=pathlib.Path('docs/contracts/TRACEABILITY.md').read_text(encoding='utf-8'); expected=[f'B{i}' for i in range(1,4)]+[f'M{i}' for i in range(1,12)]+['N1']; rows={m.group(1): m.groups() for m in re.finditer(r'^\|\s*\x60([BMN]\d+)\x60\s*\|\s*[^|]+\|\s*([^|]+)\|\s*([^|]+)\|\s*([^|]+)\|\s*([^|]+)\|\s*([^|]+)\|', txt, re.M)}; missing=[g for g in expected if g not in rows]; bad=[]; [bad.append((g,exp_cat,tid,cat_map.get(tid))) for g,r in rows.items() for exp_cat,col in zip(['positive','negative','adversarial'], r[2:5]) for tids in [re.findall(r'[A-Z]+-[A-Z0-9]+-\d+', col)] if not tids or any(cat_map.get(t)!=exp_cat for t in tids) for tid in (tids or ['NONE']) if not tids or cat_map.get(tid)!=exp_cat]; assert not missing and not bad, f'missing={missing} bad={bad}'; print(f'TRACEABILITY_OK gaps={len(rows)}/15 categories_verified=True')"
```

---

## Check 2: Test ID Uniqueness, Definition, Metadata & Minimums (5/5/3 & 3/3/2)

Verifies every test ID (`SEM-*`, `ACC-*`, `PUB-*`, `ENF-*`, `OFF-*`) is unique, every ID in `TRACEABILITY.md` is defined, every test row carries category (`positive|negative|adversarial`), gap IDs, and expected-value source (`hand|reference SQL`), and per-contract minimums hold.

```powershell
python -c "import re, pathlib; contracts={'SEMANTIC_CONTRACT.md':(5,5,3),'ACCESS_CONTRACT.md':(5,5,3),'PUBLICATION_CONTRACT.md':(5,5,3),'OFFLINE_RUNTIME_CONTRACT.md':(5,5,3),'ENFORCEMENT.md':(3,3,2)}; pat=re.compile(r'^\|\s*\x60([A-Z]+-[A-Z0-9]+-\d+)\x60\s*\|\s*(positive|negative|adversarial)\s*\|\s*([^|]+)\|\s*([^|]+)\|\s*([^|]+)\|\s*([^|]+)\|', re.M); [print(fn, 'pos=', len([1 for x in ms if x[1]=='positive']), 'neg=', len([1 for x in ms if x[1]=='negative']), 'adv=', len([1 for x in ms if x[1]=='adversarial'])) or (_ for _ in ()).throw(AssertionError(fn)) for fn,(mp,mn,ma) in contracts.items() for ms in [pat.findall(pathlib.Path('docs/contracts/'+fn).read_text(encoding='utf-8'))] if not (len([1 for x in ms if x[1]=='positive'])>=mp and len([1 for x in ms if x[1]=='negative'])>=mn and len([1 for x in ms if x[1]=='adversarial'])>=ma and all('Source: hand' in x[5] or 'Source: reference SQL' in x[5] for x in ms))]; all_ids=[m[0] for fn in contracts for m in pat.findall(pathlib.Path('docs/contracts/'+fn).read_text(encoding='utf-8'))]; assert len(all_ids)==len(set(all_ids)), 'Duplicate test IDs'; tr_ids=set(re.findall(r'\b(?:SEM|ACC|PUB|ENF|OFF)-[A-Z0-9]+-\d+\b', pathlib.Path('docs/contracts/TRACEABILITY.md').read_text(encoding='utf-8'))); undef=tr_ids-set(all_ids); assert not undef, f'Undefined in TRACEABILITY: {undef}'; print(f'TEST_VECTORS_OK total={len(all_ids)} unique={len(set(all_ids))}')"
```

---

## Check 3: No `TBD` or `TODO` in Contracts

Verifies zero `TBD` or `TODO` placeholders appear in `docs/contracts/*.md` (excluding `CHECKS.md`).

```powershell
python -c "import re, pathlib; hits=[f'{p.name}:{i+1}:{l.strip()}' for p in sorted(pathlib.Path('docs/contracts').glob('*.md')) if p.name!='CHECKS.md' for i,l in enumerate(p.read_text(encoding='utf-8').splitlines()) if re.search(r'\b(TBD|TODO)\b', l)]; assert not hits, f'TBD/TODO found: {hits}'; print('NO_TBD_TODO_OK')"
```

---

## Check 4: Kit Path Existence & `ALLOWED` / `RESTRICTED` Policy (Zero `HISTORICAL`)

Verifies every kit source path cited in `docs/contracts/*.md` exists on disk and is `ALLOWED` or `RESTRICTED` in `docs/KIT_FILE_MAP.md` (never `HISTORICAL`).

```powershell
python -c "import re, pathlib; fmap=pathlib.Path('docs/KIT_FILE_MAP.md').read_text(encoding='utf-8'); status={m.group(1):m.group(2) for m in re.finditer(r'\x60CX_Knowledge_Assistant_Build_Kit/([^\x60]+)\x60[^|]*\|[^|]*\|[^|]*\|[^|]*\|[^|]*\|\s*(ALLOWED|RESTRICTED|HISTORICAL)\s*\|', fmap)}; status.update({m.group(1):m.group(2) for m in re.finditer(r'\x60(AutoRAG_[^\x60]+)\x60[^|]*\|[^|]*\|[^|]*\|[^|]*\|[^|]*\|\s*(ALLOWED|RESTRICTED|HISTORICAL)\s*\|', fmap)}); cited=set(); [cited.update(re.findall(r'^- \x60([^\x60]+)\x60\s*\(\x60(?:ALLOWED|RESTRICTED|HISTORICAL)', p.read_text(encoding='utf-8'), re.M)) for p in pathlib.Path('docs/contracts').glob('*.md')]; missing=[c for c in cited if not pathlib.Path(c).exists()]; hist=[c for c in cited if status.get(c)=='HISTORICAL']; unmapped=[c for c in cited if c not in status and not c.startswith('docs/contracts/')]; hist_names={pathlib.Path(k).name for k,v in status.items() if v=='HISTORICAL'}; prose_hist=[f'{p.name}:{h}' for p in pathlib.Path('docs/contracts').glob('*.md') if p.name!='CHECKS.md' for l in p.read_text(encoding='utf-8').splitlines() if 'ENF-HIST-004' not in l for h in hist_names if h in l]; assert not missing and not hist and not unmapped and not prose_hist, f'missing={missing} hist={hist} unmapped={unmapped} prose_hist={prose_hist}'; print(f'KIT_CITATIONS_OK count={len(cited)} historical=0 prose_historical=0')"
```

---

## Check 5: Domain-Literal Purity Check (`P2`, Normative Sections Only)

**Word list:** `agent`, `queue`, `aht`, `service level`, `erlang`, `abandon`, `occupancy`, `shrinkage`, `wfm`, `asa`, `adherence`, `half_hour`.
**Scope & exceptions:** Scans only `Normative` sections of `docs/contracts/*.md` (excludes `Example (domain: ...)` blocks, `CHECKS.md`, `FIXTURES.md`, and allowed generic phrases `job queue`, `software agent`).

```powershell
python -c "import re, pathlib; words=['agent','queue','aht','service level','erlang','abandon','occupancy','shrinkage','wfm','asa','adherence','half_hour']; pat=re.compile(r'\b('+'|'.join(words)+r')\b', re.I); bad=[]; [bad.append(f'{p.name}: {m.group(0)}') for p in sorted(pathlib.Path('docs/contracts').glob('*.md')) if p.name not in ('CHECKS.md','FIXTURES.md') for sec in re.split(r'^##\s+', p.read_text(encoding='utf-8'), flags=re.M) if 'Normative' in sec.splitlines()[0] for clean in [re.sub(r'\b(job queue|software agent)\b','', sec, flags=re.I)] for m in pat.finditer(clean)]; assert not bad, f'Purity violations: {bad}'; print('DOMAIN_PURITY_OK violations=0')"
```

---

## Check 6: Two Non-WFM Domains per Contract

Verifies each of the 5 core contracts contains at least 2 distinct non-WFM `Example (domain: ...)` labels.

```powershell
python -c "import re, pathlib; files=['SEMANTIC_CONTRACT.md','ACCESS_CONTRACT.md','PUBLICATION_CONTRACT.md','ENFORCEMENT.md','OFFLINE_RUNTIME_CONTRACT.md']; [print(f'{fn}: domains={sorted(ds)}') or (None if len([d for d in ds if 'wfm' not in d.lower()])>=2 else (_ for _ in ()).throw(AssertionError(fn))) for fn in files for ds in [set(re.findall(r'Example \(domain:\s*([^)]+)\)', pathlib.Path('docs/contracts/'+fn).read_text(encoding='utf-8')))]]; print('NON_WFM_DOMAINS_OK')"
```

---

## Check 7: Cited Config Keys Exist in Schema or Are Mapped as New G1 Keys

Verifies every cited `<group>.<key>` in `docs/contracts/*.md` either exists in `config/config.schema.yaml` or is declared as a `New key (schema change at G1 work order)` in a contract's `Config Key Map`.

```powershell
python -c "import re, pathlib; slines=pathlib.Path('config/config.schema.yaml').read_text(encoding='utf-8').splitlines(); schema_keys=set(); grp=None; [ (grp:=m.group(1)) if (m:=re.match(r'^([a-z_]+):', l)) else (schema_keys.add(f'{grp}.{k.group(1)}') if grp and (k:=re.match(r'^\s{2}([a-z0-9_]+):', l)) else None) for l in slines ]; groups={'app','network','sources','documents','web_reader','auto_build','knowledge','refresh','model','conversation','uploads','auth','roles','benchmark','evaluation','trust','planner','answer','retrieval','privacy','temp_files','plugins','logging','backup','features','diagnosis','verifier'}; new_keys=set(); cited=set(); files=['SEMANTIC_CONTRACT.md','ACCESS_CONTRACT.md','PUBLICATION_CONTRACT.md','OFFLINE_RUNTIME_CONTRACT.md','ENFORCEMENT.md']; [ (new_keys.update(re.findall(r'^\|\s*\x60([a-z_]+\.[a-z0-9_]+)\x60\s*\|\s*New key \(schema change at G1 work order\)', t, re.M)), cited.update(m.group(1) for m in re.finditer(r'\b((?:'+'|'.join(groups)+r')\.[a-z][a-z0-9_]+)\b', t))) for fn in files for t in [pathlib.Path('docs/contracts/'+fn).read_text(encoding='utf-8')] ]; bad=sorted(k for k in cited if k not in schema_keys and k not in new_keys); assert not bad, f'Unmapped config keys: {bad}'; print(f'CONFIG_KEYS_OK cited={len(cited)} schema={len(cited & schema_keys)} new_g1={len(cited & new_keys)}')"
```

---

## Check 8: Every Test Vector References a Defined Fixture in `FIXTURES.md`

Verifies every test vector row across the 5 contracts references at least one defined `F1.*`, `F2.*`, or `F3.*` fixture heading present in `docs/contracts/FIXTURES.md`.

```powershell
python -c "import re, pathlib; ftxt=pathlib.Path('docs/contracts/FIXTURES.md').read_text(encoding='utf-8'); defined_fx=set(re.findall(r'^###\s*\x60(F[123]\.[a-z0-9_]+)\x60', ftxt, re.M)); files=['SEMANTIC_CONTRACT.md','ACCESS_CONTRACT.md','PUBLICATION_CONTRACT.md','OFFLINE_RUNTIME_CONTRACT.md','ENFORCEMENT.md']; pat=re.compile(r'^\|\s*\x60([A-Z]+-[A-Z0-9]+-\d+)\x60\s*\|\s*(?:positive|negative|adversarial)\s*\|\s*[^|]+\|\s*([^|]+)\|', re.M); bad=[]; total=0; [ (total:=total+1, bad.append((fn,m[0],fxs)) if (not fxs or any(f not in defined_fx for f in fxs)) else None) for fn in files for m in pat.findall(pathlib.Path('docs/contracts/'+fn).read_text(encoding='utf-8')) for fxs in [re.findall(r'\bF[123]\.[a-z0-9_]+\b', m[1])] ]; assert not bad, f'Missing/undefined fixtures: {bad}'; print(f'FIXTURE_REFS_OK vectors={total} defined_fixtures={len(defined_fx)}')"
```

---

## Check 9: Message-Assertion Coverage for Every User-Facing Message

Verifies every `MSG-<CONTRACT>-<NN>` defined in the Plain User-Facing Messages tables is asserted in at least one acceptance test vector.

```powershell
python -c "import re, pathlib; files=['SEMANTIC_CONTRACT.md','ACCESS_CONTRACT.md','PUBLICATION_CONTRACT.md','OFFLINE_RUNTIME_CONTRACT.md','ENFORCEMENT.md']; defined_msgs=set(); asserted_msgs=set(); [ (defined_msgs.update(re.findall(r'^\|\s*\x60(MSG-[A-Z]+-\d+)\x60\s*\|', t, re.M)), asserted_msgs.update(m for row in re.findall(r'^\|\s*\x60(?:SEM|ACC|PUB|ENF|OFF)-[A-Z0-9]+-\d+\x60.*', t, re.M) for m in re.findall(r'\bMSG-[A-Z]+-\d+\b', row))) for fn in files for t in [pathlib.Path('docs/contracts/'+fn).read_text(encoding='utf-8')] ]; missing=sorted(defined_msgs - asserted_msgs); assert not missing, f'Unasserted user messages: {missing}'; print(f'USER_MESSAGES_OK defined={len(defined_msgs)} asserted={len(defined_msgs & asserted_msgs)}')"
```

---

## Check 10: `OWN-10` Admin-UI Config Key Map Completeness

Verifies every row in every contract's `Config Key Map` has all 9 required columns (`Config Key`, `Status`, `Admin Label`, `Plain Description (Hover Help)`, `Type`, `Default`, `Recommended`, `Safe Range`, `Settings-Page Group`) non-empty and zero `"code-only"` settings.

```powershell
python -c "import re, pathlib; files=['SEMANTIC_CONTRACT.md','ACCESS_CONTRACT.md','PUBLICATION_CONTRACT.md','OFFLINE_RUNTIME_CONTRACT.md','ENFORCEMENT.md']; row_pat=re.compile(r'^\|\s*\x60([a-z_]+\.[a-z0-9_]+)\x60\s*\|(.*)$', re.M); bad=[]; total=0; [ (total:=total+1, bad.append((fn,m[0],len(cols))) if (len(cols)!=8 or any(not c.strip() for c in cols) or any('code-only' in c.lower() for c in cols)) else None) for fn in files for t in [pathlib.Path('docs/contracts/'+fn).read_text(encoding='utf-8')] for sec in [re.split(r'^##\s+1\.', t, flags=re.M)[0]] for m in row_pat.findall(sec) for cols in [[x.strip() for x in m[1].rstrip().rstrip('|').split('|')]] ]; assert total>0 and not bad, f'Invalid OWN-10 config rows: {bad}'; print(f'OWN10_CONFIG_MAP_OK rows={total} code_only=0')"
```

---

## Check 11: Existing Kit Unit & Skill Gates

```powershell
python -B -m unittest discover -s tests
python tools/check_agent_skills.py
```

---

## Check 12: Zero-IT / Zero-Admin POC Guard (`OWN-19`)

Verifies zero admin-only or IT-required terms (`pktmon`, `run as administrator`, `firewall rule`, `NTFS permission`, `certificate install`, `MSI`) appear in `docs/contracts/*.md` (excluding `CHECKS.md`), `PROJECT_HQ/WORK_ORDERS/WO-*.md`, or `autorag/proofs/**/*.py` outside sections/lines marked `post-POC`, `ENF-NOIT-*`, or explicit negations/exclusions (`zero `, `without `, `excluded`, `reject`, `never `). Includes a negative self-test (`self_test_ok=True`).

```powershell
python -c "import re, pathlib; pat=re.compile(r'\b(pktmon|run as administrator|firewall rules?|ntfs permissions?|certificate installs?|msi)\b', re.I); neg=re.compile(r'(post-poc|enf-noit-|zero\s|without\s|excluded|reject|never\s)', re.I); targets=[p for p in sorted(pathlib.Path('docs/contracts').glob('*.md')) if p.name!='CHECKS.md'] + sorted(pathlib.Path('../../../PROJECT_HQ/WORK_ORDERS').glob('WO-*.md')) + sorted(pathlib.Path('../../../autorag/proofs').rglob('*.py')); bad=[]; [bad.append(f'{p.name}: {m.group(0)} -> {line.strip()[:100]}') for p in targets for sec in re.split(r'^##\s+', p.read_text(encoding='utf-8'), flags=re.M) if 'post-poc' not in sec.splitlines()[0].lower() for line in sec.splitlines() if not neg.search(line) for m in pat.finditer(line)]; assert not bad, f'Admin/IT POC violations: {bad}'; sample='Use pktmon to capture traffic.'; assert pat.search(sample) and not neg.search(sample), 'negative self-test failed'; print(f'ZERO_IT_POC_OK files={len(targets)} violations=0 self_test=PASS')"
```
