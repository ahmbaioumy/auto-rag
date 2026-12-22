# Official Microsoft VC++ Redistributable Source (Read-Only Host Audit)

Generated read-only on `2026-12-22`. **No DLLs were copied, downloaded, or installed.**

## 1. Search Roots Checked

- `C:\Program Files\Microsoft Visual Studio` — **FOUND**
- `C:\Program Files (x86)\Microsoft Visual Studio` — **FOUND** (no matching `VC\Redist\MSVC\*\x64\Microsoft.VC14*.CRT` folder beneath it)

## 2. Official Redistributable Folder (Desktop x64 — Recommended App-Local Source)

Path: `C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Redist\MSVC\14.44.35112\x64\Microsoft.VC143.CRT`

| File | Size (B) | File Version | Product Version | SHA-256 | Authenticode Status | Signer Subject |
|---|---:|---|---|---|---|---|
| `concrt140.dll` | 324208 | 14.44.35211.0 | 14.44.35211.0 | `2405355f0a58067b258f8df33c327e3a3d716eaac5a3a5aebb757842d85bd376` | Valid | `CN=Microsoft Windows Software Compatibility Publisher, O=Microsoft Corporation, L=Redmond, S=Washington, C=US` |
| `msvcp140.dll` | 557728 | 14.44.35211.0 | 14.44.35211.0 | `0f885b509a685d2bbfa652fed26b5fb31d88fbdab0a978c641d1c7b8aa460aa9` | Valid | `CN=Microsoft Windows, O=Microsoft Corporation, L=Redmond, S=Washington, C=US` |
| `msvcp140_1.dll` | 35952 | 14.44.35211.0 | 14.44.35211.0 | `bfad5aef4c63a669e3c140655cdfdf395b6c979b400a447bd5dcb65ed8826c3d` | Valid | `CN=Microsoft Windows Software Compatibility Publisher, O=Microsoft Corporation, L=Redmond, S=Washington, C=US` |
| `msvcp140_2.dll` | 280200 | 14.44.35211.0 | 14.44.35211.0 | `3ea06f0ee098b4823cb79599df3780e7f23cce52c19aac31d2a0d47efe33a5e9` | Valid | `CN=Microsoft Windows Software Compatibility Publisher, O=Microsoft Corporation, L=Redmond, S=Washington, C=US` |
| `msvcp140_atomic_wait.dll` | 50304 | 14.44.35211.0 | 14.44.35211.0 | `640b2aefced484d0368eea5bdd06addd0658a3a70a49256e560d6923b404a479` | Valid | `CN=Microsoft Windows Software Compatibility Publisher, O=Microsoft Corporation, L=Redmond, S=Washington, C=US` |
| `msvcp140_codecvt_ids.dll` | 31872 | 14.44.35211.0 | 14.44.35211.0 | `f2069a52880ec885ee7f0511186100eb7fada0411a2b4948fafea7735b878a18` | Valid | `CN=Microsoft Windows Software Compatibility Publisher, O=Microsoft Corporation, L=Redmond, S=Washington, C=US` |
| `vccorlib140.dll` | 352384 | 14.44.35211.0 | 14.44.35211.0 | `19839407c3fdbc824e5bce189bf68ddf8097f12ec28b757797ffa0415c144ddd` | Valid | `CN=Microsoft Windows Software Compatibility Publisher, O=Microsoft Corporation, L=Redmond, S=Washington, C=US` |
| `vcruntime140.dll` | 124544 | 14.44.35211.0 | 14.44.35211.0 | `d5e4d9a3e835fa679450145d6a7d94e36573a509317111904d9b3712c30d9066` | Valid | `CN=Microsoft Windows, O=Microsoft Corporation, L=Redmond, S=Washington, C=US` |
| `vcruntime140_1.dll` | 49792 | 14.44.35211.0 | 14.44.35211.0 | `1f2d41c4aa5db0bc33ebf7b66d72943a817d7ce6cbe880502a9403823633093f` | Valid | `CN=Microsoft Windows, O=Microsoft Corporation, L=Redmond, S=Washington, C=US` |
| `vcruntime140_threads.dll` | 38528 | 14.44.35211.0 | 14.44.35211.0 | `219915cf20822f34d5e7c1fdd4e21ae7f3396881096c51036225fb8f84b47afa` | Valid | `CN=Microsoft Windows Software Compatibility Publisher, O=Microsoft Corporation, L=Redmond, S=Washington, C=US` |

Notes:
- The four required app-local DLLs identified in `vcpp_dll_audit.md` are all present in this official folder:
  - `msvcp140.dll` (557,728 B) — required by `onnxruntime.dll`, `onnxruntime_pybind11_state.pyd`, and `llama-server-impl.dll`.
  - `msvcp140_1.dll` (35,952 B) — required by `onnxruntime.dll` and `onnxruntime_pybind11_state.pyd`.
  - `vcruntime140.dll` (124,544 B) — already same byte size beside `autorag_staging\python`; not beside `llama-server.exe`.
  - `vcruntime140_1.dll` (49,792 B) — already same byte size beside `autorag_staging\python`; not beside `llama-server.exe`.
- All 10 files carry `Valid` Authenticode signatures from Microsoft Corporation.
- **Redistribution terms:** Microsoft Visual Studio 2022 Community "Distributable Code" terms apply to files under `VC\Redist\MSVC\<version>\x64\Microsoft.VC143.CRT` (app-local redistribution permitted in unmodified binary form with the application, subject to Visual Studio licence eligibility and Microsoft's redist list). Verify licence eligibility before external distribution; keep unmodified Microsoft-signed binaries.

## 3. Secondary Match Found (OneCore Variant — Not Selected for Desktop App-Local)

Path: `C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Redist\MSVC\14.44.35112\onecore\x64\Microsoft.VC143.CRT`

| File | Size (B) | File Version | Product Version | Authenticode Status | Signer Subject |
|---|---:|---|---|---|---|
| `concrt140.dll` | 301024 | 14.44.35211.0 | 14.44.35211.0 | Valid | `CN=Windows Phone, O=Microsoft Corporation, L=Redmond, S=Washington, C=US` |
| `msvcp140.dll` | 546312 | 14.44.35211.0 | 14.44.35211.0 | Valid | `CN=Windows Phone, O=Microsoft Corporation, L=Redmond, S=Washington, C=US` |
| `msvcp140_1.dll` | 26088 | 14.44.35211.0 | 14.44.35211.0 | Valid | `CN=Windows Phone, O=Microsoft Corporation, L=Redmond, S=Washington, C=US` |
| `msvcp140_2.dll` | 270304 | 14.44.35211.0 | 14.44.35211.0 | Valid | `CN=Windows Phone, O=Microsoft Corporation, L=Redmond, S=Washington, C=US` |
| `msvcp140_atomic_wait.dll` | 39424 | 14.44.35211.0 | 14.44.35211.0 | Valid | `CN=Windows Phone, O=Microsoft Corporation, L=Redmond, S=Washington, C=US` |
| `msvcp140_codecvt_ids.dll` | 21984 | 14.44.35211.0 | 14.44.35211.0 | Valid | `CN=Windows Phone, O=Microsoft Corporation, L=Redmond, S=Washington, C=US` |
| `vccorlib140.dll` | 343008 | 14.44.35211.0 | 14.44.35211.0 | Valid | `CN=Windows Phone, O=Microsoft Corporation, L=Redmond, S=Washington, C=US` |
| `vcruntime140.dll` | 113632 | 14.44.35211.0 | 14.44.35211.0 | Valid | `CN=Windows Phone, O=Microsoft Corporation, L=Redmond, S=Washington, C=US` |
| `vcruntime140_1.dll` | 38368 | 14.44.35211.0 | 14.44.35211.0 | Valid | `CN=Windows Phone, O=Microsoft Corporation, L=Redmond, S=Washington, C=US` |
| `vcruntime140_threads.dll` | 29168 | 14.44.35211.0 | 14.44.35211.0 | Valid | `CN=Windows Phone, O=Microsoft Corporation, L=Redmond, S=Washington, C=US` |
