**VERDICT: pass** *(All Steps 1–5 technical checks passed on fresh clone `%TEMP%\g0val1` at HEAD `5022653fa0ff09828058bbb5ffa557beea692575` with read-only `autorag_staging`; 3 stale quoted-output mismatches found in [G0-EVIDENCE.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/G0-EVIDENCE.md).)*

### Steps 1–5: Claimed vs Observed

| Step | Claimed ([G0-EVIDENCE.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/G0-EVIDENCE.md)) | Observed (Fresh Clone `%TEMP%\g0val1` @ `5022653`) |
|---|---|---|
| **Step 1** | Product root `autorag/`, `.gitignore`, `.gitattributes` present (**PASS**) | `.gitignore`, `.gitattributes`, `autorag/pyproject.toml` all present (`True`). |
| **Step 2** | Read-only dev PC inventory `dev_pc_only` (**PASS**) | `autorag/tests/test_pc_inventory.py`: `Ran 2 tests ... OK`. Live `collect_inventory()`: `Windows-11-10.0.26300-SP0`, `is_admin: false`, `ram_total_gb: 15.84`, `cpu_cores: 8`, `avx2_supported: true`, `disk_free_gb: 54.3`, `python_version: 3.12.16` (staged Python). |
| **Step 3** | C1 `OWN-18` `sql_table` exclusions & kit checks (**PASS**) | `OWN-18`/`sql_table` exclusions present in `ACCESS_CONTRACT.md`, `config.schema.yaml`, `poc_test.yaml`. `build_v64_bundle.py --check`: `V64_CHECK_OK members=249 local_links=99 sha256=fbded3c8...` (see Mismatch #2). Kit `unittest discover -s tests`: `Ran 124 tests in 0.881s — OK`. |
| **Step 4** | `check_kit.py` (`267 refs`) + manifest verifier incl. tamper tests (**PASS**) | `check_kit.py`: `KIT_CHECK_OK schema_keys=198 locked_keys=12 profiles=2 map_rows=100 doc_refs=267 docs=3`. `check_agent_skills.py`: `SKILL_AND_AGENT_FRONTMATTER_OK skills=23 profiles=13 subset=project-fields-only`. `test_check_kit.py` (2/2) + `test_manifest.py` incl. tamper tests (6/6): `OK`. |
| **Step 5** | Staged runtime hashes, tree hashes (3,936 + 52 files), 35 licences, `manifest --verify` (**PASS**) | `Get-FileHash`: `python.exe` = `038048509F740557C452715B3868D887B33299E162F917C6EB0837C4777D0F24` (matches [python_runtime_anchor.sha256](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/manifests/python_runtime_anchor.sha256)); `llama-server.exe` = `51C54D87C7DAA1A74FB5A4704FF1CE0B8F11F964F49E41B8DF97E7C8E337E68C`; `qwen2.5-0.5b-instruct-q4_k_m.gguf` = `74A4DA8C9FDBCD15BD1F6D01D621410D31C6FC00986F5EB687824E7B93D7A9DB`; `wheelhouse` = 25 `.whl`; `LICENCES/` = 35 files. `python -m autorag.tools.manifest --verify ... --verify-dpapi`: `{"status": "PASS", "manifest_sha256": "AFBD2A1B4D0CDD8D633D9FC5CA3E7A46B3E3BCBD474367F8E941ED2BF48AF267", "verified_assets": 30, "dpapi_anchors_verified": 1}` (see Mismatch #1). |

### Mismatches with Evidence

1. **Manifest SHA-256 / Trust Anchor ([G0-EVIDENCE.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/G0-EVIDENCE.md#L33-L34) & [L70](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/G0-EVIDENCE.md#L70)):**
   - **Claimed:** `AF6032E0699BB7D8737E8DD6F0C3259E3111B3BFE867ABF1870B693FE6445DC5`
   - **Observed:** `AFBD2A1B4D0CDD8D633D9FC5CA3E7A46B3E3BCBD474367F8E941ED2BF48AF267` (matches both `Get-FileHash` on [offline_manifest.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/manifests/offline_manifest.json) and [manifest_anchor.sha256](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/manifests/manifest_anchor.sha256) at HEAD `5022653`).
2. **V6.4 Bundle SHA-256 ([G0-EVIDENCE.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/G0-EVIDENCE.md#L61-L63)):**
   - **Claimed:** `V64_CHECK_OK members=249 local_links=99 sha256=6865d510a665968fbc6ec5c047262a9ebd78d85a3855bff1210e4802357c7704`
   - **Observed:** `V64_CHECK_OK members=249 local_links=99 sha256=fbded3c8381b2b74a2f5e556f9d180723d493572456239862b3e32bcd207b9c5`
3. **`check_kit.py` `doc_refs` Quoted Output ([G0-EVIDENCE.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/G0-EVIDENCE.md#L66)):**
   - **Claimed:** Line 19 says `267 refs`, but line 66 quotes `KIT_CHECK_OK schema_keys=198 locked_keys=12 profiles=2 doc_refs=195 docs=3`
   - **Observed:** `KIT_CHECK_OK schema_keys=198 locked_keys=12 profiles=2 map_rows=100 doc_refs=267 docs=3 scope="docs/contracts/*.md + docs/OWNER_DECISIONS.md + docs/PRD.md"`

### Cleanup & Repo State
- Junction and `%TEMP%\g0val1` deleted (`g0val1_exists=False`); `autorag_staging` intact (`real_staging_exists=True`).
- Repo HEAD: `5022653fa0ff09828058bbb5ffa557beea692575`; `git status --short`: unchanged (`?? PROJECT_HQ/WORK_ORDERS/G0-fix2-rebuttal.md`).