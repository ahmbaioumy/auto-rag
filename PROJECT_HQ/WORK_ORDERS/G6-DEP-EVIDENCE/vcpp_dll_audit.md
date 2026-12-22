# G6 Windows Native PE Import & VC++ DLL Audit

Generated offline via pure-stdlib PE32/PE32+ import-table parser (`step4_pe_imports.py`) using `C:\Users\lenovo\Desktop\Auto_RAG\autorag_staging\python\python.exe -B -I`. No DLLs were copied.

## 1. Host Folders Checked

- **Staging Python** (`C:\Users\lenovo\Desktop\Auto_RAG\autorag_staging\python`):
  - `python3.dll` (56,320 B)
  - `python312.dll` (6,970,880 B)
  - `vcruntime140.dll` (124,544 B)
  - `vcruntime140_1.dll` (49,792 B)
- **llama-server** (`C:\Users\lenovo\Desktop\Auto_RAG\autorag_staging\llama_cpp`):
  - `llama-server.exe` (10,240 B)
  - `llama-server-impl.dll` (10,349,568 B)
  - 28 supporting `ggml*.dll` / `llama*.dll` / `libomp.dll` / `mtmd.dll`
  - **Bundled VC++ runtime DLLs beside `llama-server.exe`: NONE** (no `vcruntime140*.dll`, no `msvcp140*.dll`).

## 2. Host Binary VC++ / Runtime Imports

| Binary | VC++ / CRT / OMP Imports | Missing from `(python + llama_cpp)` |
|---|---|---|
| `python.exe` | `VCRUNTIME140.dll` | *(none)* |
| `python312.dll` | `VCRUNTIME140.dll` | *(none)* |
| `llama-server.exe` | `VCRUNTIME140.dll` | *(none — present beside Python, NOT beside `llama-server.exe`)* |
| `llama-server-impl.dll` | `MSVCP140.dll`, `VCRUNTIME140.dll`, `VCRUNTIME140_1.dll` | **`MSVCP140.dll`** |

*(Note: `python312.dll` and `llama-server-impl.dll` also import `WS2_32.dll` — Windows system DLL; `llama-server.exe` runs local loopback server.)*

## 3. Native Modules in the 12 Selected Wheels

| Package | Native Modules | VC++ / CRT Imports | Network System DLLs | Missing from `(python + llama_cpp + wheel)` |
|---|---|---|---|---|
| `lxml` 6.2.1 | 7 `.pyd` files (`etree`, `objectify`, `builder`, `sax`, `_elementpath`, `html/diff`, `html/_difflib`) | `VCRUNTIME140.dll` | `WS2_32.dll` (`etree`, `objectify`) | *(none)* |
| `numpy` 2.5.5 | 19 `.pyd` + 2 `.dll` (`libscipy_openblas64_-*.dll`, renamed `msvcp140-a4c2229bdc2a2a630acdc095b4d86008.dll`) | `VCRUNTIME140.dll`, `VCRUNTIME140_1.dll`, renamed bundled `msvcp140-a4c2229bdc2a2a630acdc095b4d86008.dll` | *(none)* | *(none)* |
| `onnxruntime` 1.32.0 | `onnxruntime/capi/onnxruntime.dll`, `onnxruntime_providers_shared.dll`, `onnxruntime_pybind11_state.pyd` | **`MSVCP140.dll`**, **`MSVCP140_1.dll`**, `VCRUNTIME140.dll`, `VCRUNTIME140_1.dll` | *(none)* | **`MSVCP140.dll`**, **`MSVCP140_1.dll`** |
| `protobuf` 7.37.1 | 1 `.pyd` (`google/_upb/_message.pyd`) | *(none — `python3.dll`, `msvcrt.dll`, `KERNEL32.dll`)* | *(none)* | *(none)* |
| `pypdfium2` 5.16.0 | `pypdfium2_raw/pdfium.dll` | *(none — Windows system DLLs only)* | *(none)* | *(none)* |
| `tokenizers` 0.23.3 | `tokenizers/tokenizers.pyd` | `VCRUNTIME140.dll`, `VCRUNTIME140_1.dll` | *(none)* | *(none)* |

Pure-Python wheels (0 native modules): `python-docx`, `openpyxl`, `et_xmlfile`, `flatbuffers`, `packaging`, `typing_extensions`.

## 4. Missing DLL Summary & Required Action

Non-system DLLs **NOT bundled** beside staging Python, `llama-server`, or inside their own wheel:

1. **`MSVCP140.dll`** — required by `onnxruntime.dll`, `onnxruntime_pybind11_state.pyd`, AND `llama-server-impl.dll`.
2. **`MSVCP140_1.dll`** — required by `onnxruntime.dll` and `onnxruntime_pybind11_state.pyd`.

Also note: `VCRUNTIME140.dll` and `VCRUNTIME140_1.dll` are bundled beside `autorag_staging\python`, **not** beside `autorag_staging\llama_cpp\llama-server.exe`.

**Per top PM ruling:** Do NOT copy DLLs from `System32` or ad-hoc sources. For portable distribution, supply app-local Microsoft VC++ DLLs **only from the official Microsoft Visual C++ Redistributable**, recording exact file version, SHA-256 hash, Authenticode signature, and the Microsoft redistributable licence clause. Until pilot-PC proof runs, add a test confirming all VC++ DLLs load from our application folder (not `%SystemRoot%\System32`).

*(Also note `onnxruntime/capi/_pybind_state.py:22–28` emits a warning if `%SystemRoot%\System32\vcruntime140_1.dll` is absent, even when app-local `vcruntime140_1.dll` is present — treat as a harmless check warning, verify actual loaded DLL paths.)*
