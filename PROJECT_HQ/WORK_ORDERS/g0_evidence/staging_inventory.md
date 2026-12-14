# WO-G0 Staging & Full `REUSE_MAP` Inventory

**Generated:** 2026-12-15
**Host Scope:** `dev_pc_only` (Windows 11 x64, standard user `is_admin: false`, `avx2_supported: true`)
**Policy:** `--only-binary=:all:` (zero sdist/MSVC compiles); licence allow-list per PM Ruling #7.

---

## 1. Staged G0 Runtime, Binary, Model & Lean Wheelhouse (`autorag_staging/`, Git-Ignored)

| Category | Asset ID | Version / Commit | Licence | SHA-256 | Size (Bytes) | Status |
|---|---|---|---|---|---|---|
| Python Runtime | `python-build-standalone` | `3.12.16+20261211` | `PSF-2.0 / MPL-2.0` | `038048509F740557C452715B3868D887B33299E162F917C6EB0837C4777D0F24` (`python.exe`) | 105,472 (`python.exe`) | Staged & anchored (`python_runtime_anchor.sha256`) |
| Local LLM Binary | `llama-server` (`win-cpu-x64`) | `b13269` | `MIT` | Recorded in `offline_manifest.json` | Recorded in `offline_manifest.json` | Staged & verified |
| Tiny GGUF Model | `Qwen/Qwen2.5-0.5B-Instruct-GGUF` (`q4_k_m`) | `9217f5db79a29953eb74d5343926648285ec7e67` | `Apache-2.0` | `74A4DA8C9FDBCD15BD1F6D01D621410D31C6FC00986F5EB687824E7B93D7A9DB` | 491,400,032 | Staged & DPAPI-anchored |
| G0 Proof Wheels (25 `.whl`) | `psutil==7.0.0`, `keyring==25.7.0`, `pymssql==2.4.8`, `httpx==0.29.0`, `pytest==9.2.0`, `PyYAML==6.0.4`, `cryptography==51.0.1` + 18 transitive deps | Pinned in `offline_manifest.json` | Permissive + `LGPL-2.1` (`pymssql` only, `D22`) | All 25 pinned in `offline_manifest.json` | Complete closure in `autorag_staging/wheelhouse/` | Installed offline (`PIP_NO_INDEX=1`) |

- **Excluded from G0 Wheelhouse (PM Ruling #3):** `torch` (absent), `truststore` (deferred to G1), `smbprotocol` (deferred to G9), `pyodbc 5.5.0` (needs admin MS ODBC MSI).
- **External Trust Anchor (`OFF-TAMP-014`):** `autorag/manifests/manifest_anchor.sha256` (`3AF7A41290F4696B8D2CDF5F02653C7CACE84C9FC33BE1EC26EDFD97B57D6C40`).
- **Retained Notices:** `autorag/manifests/LICENCES/` (`python-build-standalone.NOTICE.txt`, `llama.cpp.LICENSE.txt`, `Qwen2.5-0.5B-Instruct-GGUF.LICENSE.txt`, `pymssql.LGPL-2.1.NOTICE.txt`, `WHEEL_LICENCES.md`).

---

## 2. Full `REUSE_MAP` Inventory (Not Installed in G0)

### 2.1 G1–G5 Core Packages

| Package | Pinned Target Version | Licence | Windows `cp312` Wheel Strategy | Transitive Risk / Notes |
|---|---|---|---|---|
| `SQLAlchemy` | `2.1.10` | `MIT` | `cp312-win_amd64` / `py3-none-any` | Low risk; pure-Python + optional C ext. |
| `sqlglot` | `30.40.0` | `MIT` | `py3-none-any` | Zero heavy native deps. |
| `datasketch` | `2.0.0` | `MIT` | `py3-none-any` | Depends on `numpy`/`scipy` if MinHash LSH used; check `cp312` wheels at G1. |
| `rapidfuzz` | `3.14.7` | `MIT` | `cp312-win_amd64` | Binary wheel on PyPI. |
| `dbt-semantic-interfaces` | `0.10.5` | `Apache-2.0` | `py3-none-any` | Check `pydantic` version compatibility at G1. |
| `pydantic` | `2.x` (pin exact at G1) | `MIT` | `pydantic-core` `cp312-win_amd64` | Binary wheel on PyPI. |
| `APScheduler` | `3.11.3` | `MIT` | `py3-none-any` | Pure Python; used for in-app fallback (`PUB-FEAS-023`). |
| `Alembic` | `1.x` (pin exact at G1) | `MIT` | `py3-none-any` | Pure Python. |
| `itsdangerous` | `2.2.0` | `BSD-3-Clause` | `py3-none-any` | Pure Python. |
| `structlog` | `26.1.0` | `MIT / Apache-2.0` | `py3-none-any` | Pure Python. |
| `FastAPI` | `0.168.0` | `MIT` | `py3-none-any` | Pulls `starlette`, `pydantic`. |
| `Uvicorn` | `0.30.3` | `BSD-3-Clause` | `py3-none-any` | Pure Python (`h11` already in G0). |
| `Jinja2` | `3.1.6` | `BSD-3-Clause` | `py3-none-any` | Pulls `MarkupSafe` (`cp312-win_amd64`). |
| `openpyxl` | `3.1.5` | `MIT` | `py3-none-any` | Pure Python. |
| `ranx` | `0.3.21` | `MIT` | `py3-none-any` | Check `numba`/`numpy` transitive `cp312` wheels at G4. |
| `htmx` | `2.x` (vendored JS) | `BSD-2-Clause` | Static asset | Vendored locally; zero CDN. |
| `Chart.js` | `4.4.7` (vendored JS) | `MIT` | Static asset | Vendored locally; zero CDN. |

### 2.2 G6-Deferred Heavy ML Packages (`D-REUSE-03`, Disabled Until G6 Entry)

| Package | Target Version | Licence | Windows `cp312` Binary Status | `torch` / Heavy Pull Risk |
|---|---|---|---|---|
| `docling` | `2.156.0` | `MIT` | `py3-none-any` (deps have `cp312` wheels) | **HIGH:** may pull `torch` / `transformers`; keep excluded until G6. |
| `docling-core` | `2.51.1` | `MIT` | `py3-none-any` | Low-Medium (`pydantic`). |
| `markitdown` | `0.1.10` | `MIT` | `py3-none-any` | Low-Medium. |
| `rapidocr-onnxruntime` | `1.4.4` | `Apache-2.0` | `cp312-win_amd64` (`onnxruntime`) | Medium (`onnxruntime` ~20–40 MB). |
| `fastembed` | `0.9.1` | `Apache-2.0` | `py3-none-any` + `onnxruntime` | Medium (uses ONNX Runtime, not `torch`). |
| `lancedb` | `0.42.1` | `Apache-2.0` | `cp312-win_amd64` (`pylance`) | Medium (`pyarrow` + `lance` native wheels; verify exact closure at G6). |

### 2.3 Explicitly Excluded from G0 (PM Ruling #3)

- `pyodbc 5.5.0`: excluded (requires IT-installed MS ODBC Driver 17/18 MSI, violates `OWN-19` on standard-user PCs).
- `truststore`: deferred to G1.
- `smbprotocol`: deferred to G9.
