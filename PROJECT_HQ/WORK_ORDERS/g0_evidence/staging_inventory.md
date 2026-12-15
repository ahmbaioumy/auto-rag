# WO-G0 Staging & Full `REUSE_MAP` Inventory

**Updated:** 2026-12-15 (Fix Round 1 — reconciled byte sizes, exact PyPI/npm pins, tree hashes, and upstream licence texts)
**Host Scope:** `dev_pc_only` (Windows 11 x64, standard user `is_admin: false`, `avx2_supported: true`)
**Policy:** `--only-binary=:all:` (zero sdist/MSVC compiles); licence allow-list per PM Ruling #7 + PM Fix Round 1 `certifi` MPL-2.0 exception.

---

## 1. Staged G0 Runtime, Binary, Model & Lean Wheelhouse (`autorag_staging/`, Git-Ignored)

| Category | Asset ID | Version / Commit | Licence | SHA-256 / Tree Hash | Exact Size (Bytes) | Status |
|---|---|---|---|---|---|---|
| Python Runtime (exe) | `python-build-standalone` | `3.12.16+20261211` | `PSF-2.0 / MPL-2.0` | `038048509F740557C452715B3868D887B33299E162F917C6EB0837C4777D0F24` | `91,648` | Staged & anchored (`python_runtime_anchor.sha256`) |
| Python Runtime Tree | `python-build-standalone-runtime-tree` | `3.12.16+20261211` (3,936 files incl. `python312.dll` + installed `site-packages`) | `PSF-2.0 / MPL-2.0` | Tree SHA-256 pinned in `offline_manifest.json` | Recorded in `offline_manifest.json` | Verified on every `verify_manifest()` |
| Local LLM Binary (exe) | `llama-server` (`win-cpu-x64`) | `b13269` | `MIT` | `51C54D87C7DAA1A74FB5A4704FF1CE0B8F11F964F49E41B8DF97E7C8E337E68C` | `10,240` | Staged & verified |
| Local LLM DLL Tree | `llama-cpp-runtime-tree` | `b13269` (52 files incl. `llama-server-impl.dll`, `llama.dll`, `llama-common.dll`, `ggml*.dll`, `libomp.dll`) | `MIT / Apache-2.0` | Tree SHA-256 pinned in `offline_manifest.json` | Recorded in `offline_manifest.json` | Verified on every `verify_manifest()` |
| Tiny GGUF Model | `Qwen/Qwen2.5-0.5B-Instruct-GGUF` (`q4_k_m`) | `9217f5db79a29953eb74d5343926648285ec7e67` | `Apache-2.0` | `74A4DA8C9FDBCD15BD1F6D01D621410D31C6FC00986F5EB687824E7B93D7A9DB` | `491,400,032` | Staged & DPAPI-verified |
| G0 Proof Wheels (25 `.whl`) | `psutil==7.0.0`, `keyring==25.7.0`, `pymssql==2.4.8`, `httpx==0.29.0`, `pytest==9.2.0`, `PyYAML==6.0.4`, `cryptography==51.0.1` + 18 transitive deps | All 25 exact versions pinned in `offline_manifest.json` | Permissive + `LGPL-2.1` (`pymssql` only, `D22`) + `MPL-2.0` (`certifi`, PM Fix Round 1 exception) | All 25 pinned in `offline_manifest.json` | Complete closure in `autorag_staging/wheelhouse/` | Installed offline (`PIP_NO_INDEX=1`) |

### Version Reconciliation vs Plan §4.2
- Plan §4.2 listed broad families `httpx` (`0.28.x`), `pytest` (`8.x`), `cryptography` (`44.x`). During Step 5 `pip download --only-binary=:all:` resolved current PyPI binary wheels `httpx==0.29.0` (BSD-3-Clause), `pytest==9.2.0` (MIT), and `cryptography==51.0.1` (Apache-2.0 / BSD-3-Clause). All three are permissive binary wheels, pinned with exact SHA-256s in `offline_manifest.json`, and verified across all G0 proofs and clean-copy tests.
- **External Trust Anchor (`OFF-TAMP-014`):** `autorag/manifests/manifest_anchor.sha256` (`AF6032E0699BB7D8737E8DD6F0C3259E3111B3BFE867ABF1870B693FE6445DC5`), LF-pinned via `.gitattributes`.
- **Retained Upstream Licences:** 35 real upstream licence/notice files extracted from `python-build-standalone`, `llama.cpp` (`MIT` + `LICENSE-LLVM-OpenMP`), `Qwen2.5-0.5B-Instruct-GGUF` (`Apache-2.0`), and every `.whl` `.dist-info/LICENSE*` (including `certifi` `MPL-2.0` and `pymssql` `LGPL-2.1`) in `autorag/manifests/LICENCES/`.

---

## 2. Full `REUSE_MAP` Inventory (Inspected via PyPI / npm API; Not Installed in G0)

### 2.1 G1–G5 Core Packages

| Package | Exact Pinned Version | Licence | Inspected Windows `cp312` Wheel / Asset | Exact Size (Bytes) | Transitive Risk / Notes |
|---|---|---|---|---|---|
| `SQLAlchemy` | `2.1.10` | `MIT` | `sqlalchemy-2.1.10-cp312-cp312-win_amd64.whl` | `2,453,145` (2.34 MB) | Binary `cp312` wheel confirmed on PyPI. |
| `sqlglot` | `30.40.0` | `MIT` | `sqlglot-30.40.0-py3-none-any.whl` | `878,426` (0.84 MB) | Pure Python; zero native deps. |
| `datasketch` | `2.0.0` | `MIT` | `datasketch-2.0.0-py3-none-any.whl` | `107,247` (0.10 MB) | Pure Python; pulls `numpy`/`scipy` (`cp312` wheels). |
| `rapidfuzz` | `3.14.7` | `MIT` | `rapidfuzz-3.14.7-cp312-cp312-win_amd64.whl` | `1,695,945` (1.62 MB) | Binary `cp312` wheel confirmed on PyPI. |
| `dbt-semantic-interfaces` | `0.10.5` | `Apache-2.0` | `dbt_semantic_interfaces-0.10.5-py3-none-any.whl` | `165,145` (0.16 MB) | Pure Python; verify `pydantic` range at G1. |
| `pydantic` | `2.14.4` | `MIT` | `pydantic-2.14.4-py3-none-any.whl` | `494,865` (0.47 MB) | Pinned exact; pairs with `pydantic-core` `cp312` binary wheel. |
| `APScheduler` | `3.11.3` | `MIT` | `apscheduler-3.11.3-py3-none-any.whl` | `66,024` (0.06 MB) | Pure Python; used for in-app fallback (`PUB-FEAS-023`). |
| `alembic` | `1.20.1` | `MIT` | `alembic-1.20.1-py3-none-any.whl` | `270,355` (0.26 MB) | Pinned exact; pure Python. |
| `itsdangerous` | `2.2.0` | `BSD-3-Clause` | `itsdangerous-2.2.0-py3-none-any.whl` | `16,234` (0.02 MB) | Pure Python. |
| `structlog` | `26.1.0` | `MIT / Apache-2.0` | `structlog-26.1.0-py3-none-any.whl` | `73,764` (0.07 MB) | Pure Python. |
| `fastapi` | `0.168.0` | `MIT` | `fastapi-0.168.0-py3-none-any.whl` | `162,023` (0.15 MB) | Pure Python; pulls `starlette` & `pydantic`. |
| `uvicorn` | `0.30.3` | `BSD-3-Clause` | `uvicorn-0.30.3-py3-none-any.whl` | `62,760` (0.06 MB) | Pure Python (`h11` already staged in G0). |
| `Jinja2` | `3.1.6` | `BSD-3-Clause` | `jinja2-3.1.6-py3-none-any.whl` | `134,899` (0.13 MB) | Pure Python; pulls `MarkupSafe` `cp312` binary wheel. |
| `openpyxl` | `3.1.5` | `MIT` | `openpyxl-3.1.5-py2.py3-none-any.whl` | `250,910` (0.24 MB) | Pure Python. |
| `ranx` | `0.3.21` | `MIT` | `ranx-0.3.21-py3-none-any.whl` | `99,340` (0.09 MB) | Pure Python; check `numba`/`numpy` closure at G4. |
| `htmx.org` | `2.0.11` | `0BSD` (permissive) | npm tarball (`htmx.min.js` vendored locally) | `900,356` unpacked (0.86 MB) | Pinned exact; zero CDN. |
| `chart.js` | `4.4.7` | `MIT` | npm tarball (`chart.umd.min.js` vendored locally) | `4,939,252` unpacked (4.71 MB) | Pinned exact; zero CDN. |

### 2.2 G6-Deferred Heavy ML Packages (`D-REUSE-03`, Disabled Until G6 Entry)

| Package | Exact Pinned Version | Licence | Inspected Windows `cp312` Binary Wheel | Exact Size (Bytes) | `torch` / Heavy Pull Risk |
|---|---|---|---|---|---|
| `docling` | `2.156.0` | `MIT` | `docling-2.156.0-py3-none-any.whl` | `5,367` (0.01 MB meta-pkg) | **HIGH:** transitive deps pull `torch` / `transformers`; excluded until G6. |
| `docling-core` | `2.51.1` | `MIT` | `docling_core-2.51.1-py3-none-any.whl` | `186,005` (0.18 MB) | Low-Medium (`pydantic`). |
| `markitdown` | `0.1.10` | `MIT` | `markitdown-0.1.10-py3-none-any.whl` | `102,706` (0.10 MB) | Low-Medium. |
| `rapidocr-onnxruntime` | `1.4.4` | `Apache-2.0` | `rapidocr_onnxruntime-1.4.4-py3-none-any.whl` | `14,915,192` (14.22 MB) | Medium (pulls `onnxruntime` `cp312` binary wheel). |
| `fastembed` | `0.9.1` | `Apache-2.0` | `fastembed-0.9.1-py3-none-any.whl` | `150,228` (0.14 MB) | Medium (uses ONNX Runtime, not `torch`). |
| `lancedb` | `0.42.1` | `Apache-2.0` | `lancedb-0.42.1-cp311-abi3-win_amd64.whl` | `100,081,105` (95.44 MB) | Confirmed Windows `abi3-win_amd64` wheel (~95 MB); disabled until G6. |

### 2.3 Explicitly Excluded from G0 (PM Ruling #3)

- `pyodbc 5.5.0`: excluded (requires IT-installed MS ODBC Driver 17/18 MSI, violates `OWN-19` on standard-user PCs).
- `truststore`: deferred to G1.
- `smbprotocol`: deferred to G9.
