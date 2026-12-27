# G6 Dependency Licence & Bundled-Component Table (Offline Audit)

Generated from offline wheel inspection in `C:\Users\lenovo\AppData\Local\Temp\g6-measure\wheels` and model snapshot `C:\Users\lenovo\AppData\Local\Temp\g6-measure\models_cache\models--Qdrant--paraphrase-multilingual-MiniLM-L12-v2-onnx-Q\snapshots\faf4aa4225822f3bc6376869cb1164e8e3feedd0` using `autorag_staging\python\python.exe -B -I` (no downloads, no installs).

## 1. Complete Table — 12 Selected Wheels + Embedding Model

| # | Artifact & Version | Declared Licence | Notice / Licence Files Inside Artifact | Bundled Components & Licences | Shipping Disposition / Action |
|---|---|---|---|---|---|
| 1 | `python-docx` 1.2.0 (`python_docx-1.2.0-py3-none-any.whl`) | MIT | `python_docx-1.2.0.dist-info/licenses/LICENSE` | None (pure Python; requires `lxml` and `typing_extensions`). | Retain LICENSE notice. Inherits `lxml` obligations below. |
| 2 | `lxml` 6.2.1 (`lxml-6.2.1-cp312-cp312-win_amd64.whl`) | BSD-3-Clause | `lxml-6.2.1.dist-info/licenses/LICENSE.txt`, `lxml-6.2.1.dist-info/licenses/LICENSES.txt` | Per `LICENSES.txt:1–127`: (a) **ElementTree / cElementTree** derivative (`_elementpath.py`, `selftest*.py`) — ElementTree / **PSF-2.0**; (b) **difflib** fork in `lxml.html` — **PSF-2.0**; (c) **lxml.cssselect / lxml.html** — **BSD**; (d) `test.py` — **GPL** (aggregation note in `LICENSES.txt:18–22`; test runner only); (e) **isoschematron** XSL/RNG resources — ISO RelaxNG notice + Rick Jelliffe / Academia Sinica notices; (f) Binary wheel static libs (`LICENSES.txt:39–127`): **zlib** (`ZLIB_VERSION "1.4"` per `lxml/includes/extlibs/zlib.h:44`) — **zlib-license**; **iconv** — **LGPL-2.1 → BL-G10-01** (`LICENSES.txt:49`, URL `https://www.gnu.org/licenses/old-licenses/lgpl-2.1.en.html`), **GNU `libiconv` 1.19** for Windows wheels (verified read-only from the exact `lxml-6.2.1` release tag build config: `.github/workflows/wheels.yml:48,87,189` sets `WINDOWS_LIBICONV_VERSION: "1.19"` → `LIBICONV_VERSION`; `buildlibxml.py:270` sets `LIBICONV_LOCATION = 'https://ftp.gnu.org/pub/gnu/libiconv/'`; `buildlibxml.py:402` pins `libiconv-1.19.tar.gz` SHA-256 `88dd96a8c0464eca144fc791ae60cd31cd8ee78321e67397e25fc095c4a19aa6`; note `lxml/CHANGES.txt:430` also notes `etree.ICONV_COMPILED_VERSION`, while the non-Windows default in `wheels.yml:43` is `"1.18"`); **libxml2** (`LIBXML_DOTTED_VERSION "2.11.9"` per `lxml/includes/libxml/xmlversion.h:32`, matching `wheels.yml:46`) — **MIT**; **libxslt** (`LIBXSLT_DOTTED_VERSION "1.1.45"` per `lxml/includes/libxslt/xsltconfig.h:23`, matching `wheels.yml:47`) — **MIT**; **libexslt** — **MIT**. | Preserve `LICENSE.txt` and `LICENSES.txt`. LGPL-2.1 → BL-G10-01 compliance record: GNU **libiconv 1.19** (`https://ftp.gnu.org/pub/gnu/libiconv/libiconv-1.19.tar.gz`, SHA-256 `88dd96a8c0464eca144fc791ae60cd31cd8ee78321e67397e25fc095c4a19aa6`); include source/written offer if distributing externally. |
| 3 | `openpyxl` 3.1.5 (`openpyxl-3.1.5-py2.py3-none-any.whl`) | MIT | `openpyxl-3.1.5.dist-info/LICENCE.rst` | None (pure Python; requires `et_xmlfile`). | Retain `LICENCE.rst`. |
| 4 | `et_xmlfile` 2.0.0 (`et_xmlfile-2.0.0-py3-none-any.whl`) | MIT | `et_xmlfile-2.0.0.dist-info/AUTHORS.txt`, `LICENCE.python`, `LICENCE.rst` | Includes `LICENCE.python` notice (PSF-style notice for derived CPython code). | Retain all 3 notice files. |
| 5 | `pypdfium2` 5.16.0 (`pypdfium2-5.16.0-py3-none-win_amd64.whl`) | BSD-3-Clause, Apache-2.0, dependency licenses | 37 files under `pypdfium2-5.16.0.dist-info/licenses/` (full inventory in Section 2 below). | Wrapper: **Apache-2.0 OR BSD-3-Clause** + `CC-BY-4.0.txt`. Bundled `pdfium.dll` (`BUILD_LICENSES/`): PDFium, pdfium-binaries, Abseil, AGG 2.3, Dragonbox (Apache-2/LLVM & Boost), fast_float, FreeType, HarfBuzz, Highway, ICU (Unicode License v3), lcms, libjpeg-turbo (IJG & md), libopenjpeg, libpng, libtiff, libyuv, simdutf, zlib, Brotli (`pbin_and_sbuild/brotli.txt`), llvm-libc (`all_except_musl/llvm-libc.txt`). Wheel also carries platform/build-specific notice dirs (`android/`, `cibw_musl/`, `pbin_musl/`, `v8_xfa/`) — included in wheel notice tree; do not treat as proof those components are enabled on Windows. | Preserve the complete `licenses/` tree from the wheel when shipping. |
| 6 | `onnxruntime` 1.32.0 (`onnxruntime-1.32.0-cp312-cp312-win_amd64.whl`) | MIT License | `onnxruntime/LICENSE`, `onnxruntime/ThirdPartyNotices.txt` (6,325 lines) | See Section 3 summary of `ThirdPartyNotices.txt` (Microsoft open-source written offer header + LGPL debugging clause + ggml, abseil-cpp, cpuinfo, sentencepiece, OpenSSL, rapidjson, boost, libb64, pthreads4w, mimalloc, curl, mbedtls, neural-compressor, flash-attention, neural-speed, kleidiai, **microsoft/cpp_client_telemetry**, DeepGEMM, etc.). Also dynamically imports MSVC runtime DLLs (see `vcpp_dll_audit.md`). | Retain `LICENSE` and full `ThirdPartyNotices.txt` verbatim (includes Microsoft's written-offer notice at L5–L18). |
| 7 | `flatbuffers` 26.12.11 (`flatbuffers-26.12.11-py3-none-any.whl`) | Apache 2.0 | `flatbuffers-26.12.11.dist-info/licenses/LICENSE` | None (pure Python). | Retain `LICENSE`. |
| 8 | `numpy` 2.5.5 (`numpy-2.5.5-cp312-cp312-win_amd64.whl`) | `BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0` | 48 licence/notice entries under `numpy-2.5.5.dist-info/licenses/`, `numpy/ma/LICENSE`, `numpy/random/LICENSE.md`, `numpy/_core/include/numpy/random/LICENSE.txt` | Main `LICENSE.txt` (914 lines) explicitly declares for `numpy.libs\libscipy_openblas*.dll` (`scipy-openblas` `0.3.34.237.2` per `numpy/__config__.py:77,87`): **OpenBLAS** — **BSD-3-Clause** & **BSD-3-Clause-Open-MPI** (`https://github.com/OpenMathLib/OpenBLAS/`); **GCC runtime library** (statically linked `libgfortran`) — **GPL-3.0-or-later WITH GCC-exception-3.1** (`numpy-2.5.5.dist-info/licenses/LICENSE.txt:131–155`, `Availability: https://gcc.gnu.org/git/?p=gcc.git;a=tree;f=libgfortran`, `Copyright (C) 2002-2017 Free Software Foundation, Inc.`, referencing `COPYING3` and `COPYING.RUNTIME`; full **GCC Runtime Library Exception, Version 3.1, 31 March 2009** at `LICENSE.txt:165–236` and **GPLv3, 29 June 2007** at `LICENSE.txt:240–914`). **Exact GCC/`libgfortran` compiler version number is NOT recorded in `LICENSE.txt`, `METADATA`, `WHEEL`, `numpy/__config__.py`, or embedded strings of `numpy.libs/libscipy_openblas64_-4e39871015dc1470c682dc512497ee22.dll`** (DLL contains only source paths `libgfortran/io/read.c`, `libgfortran/io/unit.c`, `libgfortran/runtime/error.c`). Subcomponent notices: pocketfft, lapack_lite, ma, random (distributions, mt19937, pcg64, philox, sfc64, splitmix64), libdivide, pythoncapi-compat, highway, dragon4, x86-simd-sort, svml. Wheel also bundles renamed `numpy.libs/msvcp140-a4c2229bdc2a2a630acdc095b4d86008.dll`. | Preserve entire `numpy-2.5.5.dist-info/licenses/` tree (includes full GPL-3.0 + GCC Runtime Library Exception 3.1 text). |
| 9 | `packaging` 26.4 (`packaging-26.4-py3-none-any.whl`) | `Apache-2.0 OR BSD-2-Clause` | `packaging-26.4.dist-info/licenses/LICENSE`, `LICENSE.APACHE`, `LICENSE.BSD` (plus `packaging/licenses/`) | None (pure Python). | Retain `LICENSE`, `LICENSE.APACHE`, `LICENSE.BSD`. |
| 10 | `protobuf` 7.37.1 (`protobuf-7.37.1-cp310-abi3-win_amd64.whl`) | BSD-3-Clause | `protobuf-7.37.1.dist-info/LICENSE` | Includes native `google/_upb/_message.pyd` (covered by repo BSD-3-Clause; redistribution terms in `LICENSE:3–15`). | Retain `LICENSE`. |
| 11 | `tokenizers` 0.23.3 (`tokenizers-0.23.3-cp310-abi3-win_amd64.whl`) | Apache Software License (classifier only in `METADATA`) | **NONE** (0 licence/notice files inside the wheel) | Native Rust extension `tokenizers/tokenizers.pyd`. Installed `--no-deps (its Requires-Dist huggingface-hub is deliberately NOT installed)`. | **Action required:** **to add from Apache-2.0 standard text** (plus attribution to Hugging Face `tokenizers` 0.23.3) in our shipping `THIRD_PARTY_NOTICES` bundle. |
| 12 | `typing_extensions` 4.16.0 (`typing_extensions-4.16.0-py3-none-any.whl`) | `PSF-2.0` | `typing_extensions-4.16.0.dist-info/licenses/LICENSE` | None (pure Python). | Retain `LICENSE`. |
| M | Model: `Qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q` @ `faf4aa4225822f3bc6376869cb1164e8e3feedd0` (6 files) | **Apache-2.0** (YAML front-matter in `README.md:2`) | `README.md` (no separate `LICENSE` file in snapshot) | Quantized ONNX port of `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`. | **Action required:** Add Apache-2.0 standard text + attribution noting both `Qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q` (commit `faf4aa4225822f3bc6376869cb1164e8e3feedd0`) and upstream `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`. |

## 2. `pypdfium2` 5.16.0 — Complete Wheel Notice Inventory (37 files)

Wrapper notices (`LICENSES/`):
- `LICENSES/Apache-2.0.txt`
- `LICENSES/BSD-3-Clause.txt`
- `LICENSES/CC-BY-4.0.txt`

Core `BUILD_LICENSES/` notices:
- `abseil.txt` (Apache-2.0 via `SHARED/Apache-2.0.txt`)
- `agg23.txt` (AGG 2.3 notice)
- `dragonbox-Apache2-LLVM.txt` (Apache-2.0 + LLVM exception)
- `dragonbox-Boost.txt` (Boost Software License 1.0)
- `fast_float.txt` (MIT)
- `freetype.txt` (FreeType Project License)
- `harfbuzz.txt` (Old MIT)
- `highway.txt` (Apache-2.0 via `SHARED/Apache-2.0.txt`)
- `icu.txt` (Unicode License V3)
- `lcms.txt` (Little CMS notice)
- `libjpeg_turbo.ijg` & `libjpeg_turbo.md` (IJG / libjpeg-turbo licences)
- `libopenjpeg.txt` (OpenJPEG BSD-style notice)
- `libpng.txt` (libpng notice)
- `libtiff.txt` (Sam Leffler / libtiff notice)
- `libyuv.txt` (BSD-style)
- `pdfium-binaries.txt` (Copyright 2014–2026 Benoit Blanchon)
- `pdfium.txt` (Copyright 2014 The PDFium Authors)
- `simdutf.txt` (simdutf authors notice)
- `zlib.txt` (zlib notice)
- `SHARED/Apache-2.0.txt`
- `all_except_musl/llvm-libc.txt`
- `pbin_and_sbuild/brotli.txt`

Platform / optional build-variant notice directories included in the wheel (not proof of Windows inclusion):
- `android/`: `catapult.txt`, `cpu_features.txt`, `libunwind.txt`
- `cibw_musl/`: `libgcc_and_libstdc++.txt` (GCC Runtime Library Exception)
- `pbin_musl/`: `musl.txt` (MIT)
- `v8_xfa/`: `bigint.txt`, `fdlibm.txt`, `fp16.txt`, `inspector_protocol.txt`, `strongtalk.txt`, `v8.txt`

## 3. `onnxruntime` 1.32.0 — `ThirdPartyNotices.txt` Summary (6,325 lines)

- **Header (L1–L19):** Microsoft standard third-party notice header, source availability at `http://3rdpartysource.microsoft.com` (or US $5.00 physical media offer), plus reverse-engineering carve-out for debugging LGPL libraries.
- **Named component URLs / sections spotted in the file:**
  - `L22`: `ggml-org/ggml` (MIT)
  - `L2761`: `GetSystemTimeAsFileTime` (BSD snippet)
  - `L2798`: `abseil/abseil-cpp`
  - `L3413`: `openucx/ucx`
  - `L3529`: `mpi4py/mpi4py`
  - `L4044`: `aappleby/smhasher`
  - `L4057`: `mestevens/gtest-ios-framework`
  - `L4084`: `dmlc/dlpack`
  - `L4294`: `emscripten-core/emsdk`
  - `L4330`: `apple/coremltools`
  - `L4351`: `facebook/react-native`
  - `L4379`: `pytorch/cpuinfo`
  - `L4475`: `google/sentencepiece`
  - `L4737`: `openssl/openssl`
  - `L4918`: `Tencent/rapidjson`
  - `L4980`: `boostorg/boost`
  - `L5008`: `libb64/libb64`
  - `L5022`: `posix pthread library` (`pthreads4w`)
  - `L5229`: `Triton Inference Server & Client`
  - `L5259`: `microsoft/mimalloc`
  - `L5287`: `tensorflow/tfjs`
  - `L5496`: `curl`
  - `L5525`: `Mbed-TLS/mbedtls`
  - `L5538`: `intel/neural-compressor`
  - `L5744`: `FlashAttention` (`Dao-AILab/flash-attention`)
  - `L5780`: `intel/neural-speed`
  - `L6022`: `arm/kleidiai`
  - `L6094`: **`microsoft/cpp_client_telemetry`** (`https://github.com/microsoft/cpp_client_telemetry/`) — relevant to runtime telemetry disabling (see `network_entry_points.md`)
  - `L6302`: `DeepSeek DeepGEMM`

## 4. Open Items Requiring Pre-Ship Action (No "Unknown" Entries)

1. **`lxml` bundled GNU `libiconv` (resolved from exact `lxml-6.2.1` release tag):** Licence is **LGPL-2.1 → BL-G10-01** (`LICENSES.txt:49`). Windows wheel build uses **GNU `libiconv` 1.19** (`https://raw.githubusercontent.com/lxml/lxml/lxml-6.2.1/.github/workflows/wheels.yml:48,87,189`, `WINDOWS_LIBICONV_VERSION: "1.19"`), source archive `https://ftp.gnu.org/pub/gnu/libiconv/libiconv-1.19.tar.gz` (`https://raw.githubusercontent.com/lxml/lxml/lxml-6.2.1/buildlibxml.py:270,402`, SHA-256 `88dd96a8c0464eca144fc791ae60cd31cd8ee78321e67397e25fc095c4a19aa6`). Include LGPL-2.1 → BL-G10-01 compliance / written offer or source archive when distributing externally.
2. **`numpy` bundled `libgfortran` (GCC Runtime Library Exception 3.1 documented):** Covered by `GPL-3.0-or-later WITH GCC-exception-3.1` (`numpy-2.5.5.dist-info/licenses/LICENSE.txt:131–155`; full **GCC Runtime Library Exception, Version 3.1, 31 March 2009** at `LICENSE.txt:165–236`; full GPLv3 at `LICENSE.txt:240–914`). `scipy-openblas` version is `0.3.34.237.2` (`numpy/__config__.py:77,87`). Exact GCC/`libgfortran` build version is **not recorded inside the wheel** (must be read from the upstream `scipy-openblas` 0.3.34.237.2 Windows build config if needed for compliance).
3. **`tokenizers` 0.23.3**: Licence is Apache-2.0 (classifier only). Wheel omits the text file → **to add from Apache-2.0 standard text** in our shipping notice bundle.
4. **Embedding model**: `README.md` declares Apache-2.0. Add Apache-2.0 standard text + attribution to `Qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q` and upstream `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` in our shipping notice bundle.
