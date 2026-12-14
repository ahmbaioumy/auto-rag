# Contracts Acceptance Checks (`WO-K2` Deliverable 8)

**Status:** Read-only, docs-only verification commands (run from `CX_Knowledge_Assistant_Build_Kit/`).
**Rule:** Never run `build_golden.py`, `run_core_harness.py`, or `build_v64_bundle.py` (bundle checks use `--check` only).

---

## Check 1: Traceability Completeness (`B1–B3`, `M1–M11`, `N1`)

Verifies all 15 gaps appear in `docs/contracts/TRACEABILITY.md` with non-empty positive, negative, and adversarial test IDs and an execution-evidence gate.

```powershell
python -c "import re, pathlib; txt=pathlib.Path('docs/contracts/TRACEABILITY.md').read_text(encoding='utf-8'); expected=[f'B{i}' for i in range(1,4)]+[f'M{i}' for i in range(1,12)]+['N1']; rows={m.group(1): m.groups() for m in re.finditer(r'^\|\s*\x60([BMN]\d+)\x60\s*\|\s*[^|]+\|\s*([^|]+)\|\s*([^|]+)\|\s*([^|]+)\|\s*([^|]+)\|\s*([^|]+)\|', txt, re.M)}; missing=[g for g in expected if g not in rows]; empty=[g for g,r in rows.items() if any(not re.search(r'[A-Z]+-[A-Z0-9]+-\d+', c) for c in r[2:5])]; assert not missing and not empty, f'missing={missing} empty={empty}'; print(f'TRACEABILITY_OK gaps={len(rows)}/15')"
```

---

## Check 2: Test ID Uniqueness, Definition, Metadata & Minimums (5/5/3 & 3/3/2)

Verifies every test ID (`SEM-*`, `ACC-*`, `PUB-*`, `ENF-*`, `OFF-*`) is unique, every ID in `TRACEABILITY.md` is defined, every test row carries category (`positive|negative|adversarial`), gap IDs, and expected-value source (`hand|reference SQL`), and per-contract minimums hold.

```powershell
python -c "import re, pathlib; contracts={'SEMANTIC_CONTRACT.md':(5,5,3),'ACCESS_CONTRACT.md':(5,5,3),'PUBLICATION_CONTRACT.md':(5,5,3),'OFFLINE_RUNTIME_CONTRACT.md':(5,5,3),'ENFORCEMENT.md':(3,3,2)}; pat=re.compile(r'^\|\s*\x60([A-Z]+-[A-Z0-9]+-\d+)\x60\s*\|\s*(positive|negative|adversarial)\s*\|\s*([^|]+)\|\s*([^|]+)\|\s*([^|]+)\|\s*([^|]+)\|', re.M); [print(fn, 'pos=', len([1 for x in ms if x[1]=='positive']), 'neg=', len([1 for x in ms if x[1]=='negative']), 'adv=', len([1 for x in ms if x[1]=='adversarial'])) or (_ for _ in ()).throw(AssertionError(fn)) for fn,(mp,mn,ma) in contracts.items() for ms in [pat.findall(pathlib.Path('docs/contracts/'+fn).read_text(encoding='utf-8'))] if not (len([1 for x in ms if x[1]=='positive'])>=mp and len([1 for x in ms if x[1]=='negative'])>=mn and len([1 for x in ms if x[1]=='adversarial'])>=ma and all('Source: hand' in x[5] or 'Source: reference SQL' in x[5] for x in ms))]; all_ids=[m[0] for fn in contracts for m in pat.findall(pathlib.Path('docs/contracts/'+fn).read_text(encoding='utf-8'))]; assert len(all_ids)==len(set(all_ids)), 'Duplicate test IDs'; tr_ids=set(re.findall(r'\b(?:SEM|ACC|PUB|ENF|OFF)-[A-Z0-9]+-\d+\b', pathlib.Path('docs/contracts/TRACEABILITY.md').read_text(encoding='utf-8'))); undef=tr_ids-set(all_ids); assert not undef, f'Undefined in TRACEABILITY: {undef}'; print(f'TEST_VECTORS_OK total={len(all_ids)} unique={len(set(all_ids))}')"
```

---

## Check 3: No `TBD` or `TODO` in Contracts

Verifies zero `TBD` or `TODO` placeholders appear in `docs/contracts/*.md`.

```powershell
python -c "import re, pathlib; hits=[f'{p.name}:{i+1}:{l.strip()}' for p in sorted(pathlib.Path('docs/contracts').glob('*.md')) if p.name!='CHECKS.md' for i,l in enumerate(p.read_text(encoding='utf-8').splitlines()) if re.search(r'\b(TBD|TODO)\b', l)]; assert not hits, f'TBD/TODO found: {hits}'; print('NO_TBD_TODO_OK')"
```

---

## Check 4: Kit Path Existence & `ALLOWED` / `RESTRICTED` Policy (Zero `HISTORICAL`)

Verifies every kit source path cited in `docs/contracts/*.md` exists on disk and is `ALLOWED` or `RESTRICTED` in `docs/KIT_FILE_MAP.md` (never `HISTORICAL`).

```powershell
python -c "import re, pathlib; fmap=pathlib.Path('docs/KIT_FILE_MAP.md').read_text(encoding='utf-8'); status={m.group(1):m.group(2) for m in re.finditer(r'\x60CX_Knowledge_Assistant_Build_Kit/([^\x60]+)\x60[^|]*\|[^|]*\|[^|]*\|[^|]*\|[^|]*\|\s*(ALLOWED|RESTRICTED|HISTORICAL)\s*\|', fmap)}; status.update({m.group(1):m.group(2) for m in re.finditer(r'\x60(AutoRAG_[^\x60]+)\x60[^|]*\|[^|]*\|[^|]*\|[^|]*\|[^|]*\|\s*(ALLOWED|RESTRICTED|HISTORICAL)\s*\|', fmap)}); cited=set(); [cited.update(re.findall(r'^- \x60([^\x60]+)\x60', p.read_text(encoding='utf-8'), re.M)) for p in pathlib.Path('docs/contracts').glob('*.md')]; missing=[c for c in cited if not pathlib.Path(c).exists()]; hist=[c for c in cited if status.get(c)=='HISTORICAL']; unmapped=[c for c in cited if c not in status and not c.startswith('docs/contracts/')]; assert not missing and not hist and not unmapped, f'missing={missing} hist={hist} unmapped={unmapped}'; print(f'KIT_CITATIONS_OK count={len(cited)} historical=0')"
```

---

## Check 5: Domain-Literal Purity Check (`P2`, Normative Sections Only)

**Word list:** `agent`, `queue`, `aht`, `service level`, `erlang`, `abandon`, `occupancy`, `shrinkage`, `wfm`, `asa`, `adherence`, `half_hour`.
**Scope & exceptions:** Scans only `Normative` sections of `docs/contracts/*.md` (excludes `Example (domain: ...)` blocks, `CHECKS.md`, and allowed generic phrases `job queue`, `software agent`, and owner-mandated P4 stage names).

```powershell
python -c "import re, pathlib; words=['agent','queue','aht','service level','erlang','abandon','occupancy','shrinkage','wfm','asa','adherence','half_hour']; pat=re.compile(r'\b('+'|'.join(words)+r')\b', re.I); bad=[]; [bad.append(f'{p.name}: {m.group(0)}') for p in sorted(pathlib.Path('docs/contracts').glob('*.md')) if p.name!='CHECKS.md' for sec in re.split(r'^##\s+', p.read_text(encoding='utf-8'), flags=re.M) if 'Normative' in sec.splitlines()[0] for clean in [re.sub(r'\b(job queue|software agent)\b','', sec, flags=re.I)] for m in pat.finditer(clean)]; assert not bad, f'Purity violations: {bad}'; print('DOMAIN_PURITY_OK violations=0')"
```

---

## Check 6: Two Non-WFM Domains per Contract

Verifies each of the 5 core contracts contains at least 2 distinct non-WFM `Example (domain: ...)` labels.

```powershell
python -c "import re, pathlib; files=['SEMANTIC_CONTRACT.md','ACCESS_CONTRACT.md','PUBLICATION_CONTRACT.md','ENFORCEMENT.md','OFFLINE_RUNTIME_CONTRACT.md']; [print(f'{fn}: domains={sorted(ds)}') or (None if len([d for d in ds if 'wfm' not in d.lower()])>=2 else (_ for _ in ()).throw(AssertionError(fn))) for fn in files for ds in [set(re.findall(r'Example \(domain:\s*([^)]+)\)', pathlib.Path('docs/contracts/'+fn).read_text(encoding='utf-8')))]]; print('NON_WFM_DOMAINS_OK')"
```

---

## Check 7: Existing Kit Unit & Skill Gates

```powershell
python -B -m unittest discover -s tests
python tools/check_agent_skills.py
```
