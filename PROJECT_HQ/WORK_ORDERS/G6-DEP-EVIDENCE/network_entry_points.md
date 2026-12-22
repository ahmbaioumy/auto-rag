# G6 Network & Telemetry Entry Points (Offline Wheel Source Scan)

Generated read-only by extracting the target wheels (`numpy`, `lxml`, `tokenizers`, `onnxruntime`) from `C:\Users\lenovo\AppData\Local\Temp\g6-measure\wheels` into a temporary directory (deleted immediately after scan) using `autorag_staging\python\python.exe -B -I` via `step3_network_scan.py`.

This list supports the top PM ruling **[v2.1-G-criterion]**: *"no network path reachable from our code + zero-send proof"* (with a static scan test verifying our code never invokes any entry point below).

---

## 1. `numpy` 2.5.5 (`numpy-2.5.5-cp312-cp312-win_amd64.whl`)

| File : Line (inside wheel) | Entry Point / Symbol | Network Mechanism | Required Control |
|---|---|---|---|
| `numpy/lib/_datasource.py:154` | `open(path, mode='r', ...)` | Wrapper delegating to `DataSource.open`. | Never import or call `numpy.lib._datasource` or `DataSource`. |
| `numpy/lib/_datasource.py:196` | `class DataSource` | Handles `http://`, `ftp://`, etc. URLs. | Static scan forbids `DataSource`, `_datasource`, `Repository`. |
| `numpy/lib/_datasource.py:303, 323, 333` | `DataSource.exists()` (`_isurl` / `urlopen`) | `from urllib.request import urlopen`; `with urlopen(path) as openedurl:` | Forbidden by static scan test. |
| `numpy/lib/_datasource.py:395, 464, 465, 475` | `DataSource._cache()` | `from urllib.request import urlopen`; `netfile = urlopen(path)` | Forbidden by static scan test. |
| `numpy/lib/_datasource.py:483` | `DataSource.open(path, ...)` | Invokes `_cache()` for remote URLs. | Forbidden by static scan test. |
| `numpy/lib/_datasource.py:568, 650` | `Repository` / `Repository.open()` | Subclass of `DataSource` for base URLs. | Forbidden by static scan test. |

No other non-test `numpy/*.py` file matched `urlopen`, `import urllib`, `from urllib`, `import socket`, or `import http.client`.

---

## 2. `lxml` 6.2.1 (`lxml-6.2.1-cp312-cp312-win_amd64.whl`)

### 2a. Python modules with URL / network loading

| File : Line (inside wheel) | Entry Point / Symbol | Network Mechanism | Required Control |
|---|---|---|---|
| `lxml/ElementInclude.py:54, 55, 113` | `default_loader` / `include()` | `from urllib.request import urlopen`; `f = urlopen(href)` | Never import or use `lxml.ElementInclude`. |
| `lxml/html/__init__.py:1092, 1100, 1105–1107, 1120` | `open_http_urllib(method, url, values)` | `from urllib.request import urlopen`; `return urlopen(url, data)` | Never import or use `lxml.html` form submission / URL loaders. |
| `lxml/html/__init__.py:1904, 1908` | `XHTMLParser(load_dtd=True)`, `XHTMLParser(dtd_validation=True)` | Enables DTD loading/validation (can trigger entity/DTD resolution). | Always pass `load_dtd=False, dtd_validation=False, no_network=True, resolve_entities=False`. |
| `lxml/html/html5parser.py` (L20, L24, L230) | `html5parser.parse()` / `urlopen` | `from urllib.request import urlopen`; `fp = urlopen(filename_url_or_file)` | Never import or use `lxml.html.html5parser`. |

### 2b. Native `lxml/etree.cp312-win_amd64.pyd` & `lxml/objectify.cp312-win_amd64.pyd`

- PE import table shows both `lxml/etree.cp312-win_amd64.pyd` and `lxml/objectify.cp312-win_amd64.pyd` import **`WS2_32.dll`** (via bundled libxml2 HTTP/FTP nanohttp/nanoftp code).
- Parser security flag strings present in `lxml/etree.cp312-win_amd64.pyd`:
  - `no_network` (7 occurrences) — **MUST be `True`**
  - `resolve_entities` (7 occurrences) — **MUST be `False`**
  - `load_dtd` (5 occurrences) — **MUST be `False`**
  - `dtd_validation` (5 occurrences) — **MUST be `False`**
  - `huge_tree` (7 occurrences) — **MUST be `False`**
- Note: `lxml` wheel contains no `etree.pyi` stub; flag names verified directly in the binary symbol/docstring strings.
- **Required control:** All XML parsing in our code uses a locked `etree.XMLParser(no_network=True, resolve_entities=False, load_dtd=False, dtd_validation=False, huge_tree=False)` helper (no bare `etree.parse` / `etree.fromstring` without that parser). Verified by static scan test AND hostile DOCX/XLSX external-entity + external-link fixture tests under the full network guard.

---

## 3. `tokenizers` 0.23.3 (`tokenizers-0.23.3-cp310-abi3-win_amd64.whl`)

| File : Line (inside wheel) | Entry Point / Symbol | Network / Local Behavior | Required Control |
|---|---|---|---|
| `tokenizers/__init__.py:89` | Native loader | Loads `tokenizers/tokenizers.pyd` (Rust extension). No `huggingface_hub` import in `__init__.py`. | Verify zero-send at import time as a standard user under **[v2.1-H]** (own-process `psutil` socket watchdog over PID tree + Python socket guard + local `127.0.0.1` trap port, with native positive control). |
| `tokenizers/__init__.pyi:1060` | `Tokenizer.from_buffer(buffer: bytes)` | **Local only** (deserializes in-memory bytes). | Allowed (with validated/hashed bytes). |
| `tokenizers/__init__.pyi:1072` | `Tokenizer.from_file(path: str)` | **Local only** (reads validated local `tokenizer.json`). | **Allowed primary API** after path-ALLOW validator + SHA-256 check. |
| `tokenizers/__init__.pyi:1104` | `Tokenizer.from_str(json: str)` | **Local only** (deserializes JSON string). | **Allowed primary API** after path-ALLOW validator + SHA-256 check. |
| `tokenizers/__init__.pyi:1085` | `Tokenizer.from_pretrained(identifier, revision=..., token=None)` | **NETWORK-CAPABLE** (delegates to `huggingface_hub` to download model files). | **FORBIDDEN.** Static scan forbids `from_pretrained`; runtime test asserts `huggingface_hub` and `hf_xet` are absent AND `Tokenizer.from_pretrained(...)` fails closed without network I/O. |

*(Docstring examples only, not executable paths: `tokenizers/__init__.pyi:120, 685`, `tokenizers/decoders/__init__.pyi:136`, and an error message mentioning `wget` in `tokenizers/implementations/sentencepiece_unigram.py:156`.)*

---

## 4. `onnxruntime` 1.32.0 (`onnxruntime-1.32.0-cp312-cp312-win_amd64.whl`)

| File : Line (inside wheel) | Entry Point / Symbol | Telemetry / Network Behavior | Required Control |
|---|---|---|---|
| `onnxruntime/__init__.py:54` | `disable_telemetry_events` (re-exported from `capi._pybind_state`) | Disables ONNX Runtime telemetry events. | **MUST be called before constructing the first `InferenceSession`**. Test asserts call ordering. |
| `onnxruntime/__init__.py:55` | `enable_telemetry_events` | Enables ONNX Runtime telemetry events. | **FORBIDDEN.** Static scan forbids calling `enable_telemetry_events`. |
| `onnxruntime/__init__.py:381` | `preload_dlls(cuda=True, cudnn=True, msvc=True, directory=None)` | Local DLL preloading helper (no network). | Never rely on implicit system CUDA/cuDNN; CPU-only. |
| `onnxruntime/ThirdPartyNotices.txt:6094` | `microsoft/cpp_client_telemetry` (`https://github.com/microsoft/cpp_client_telemetry/`) | Microsoft C++ client telemetry library bundled/referenced in build. | Verify zero outbound traffic at import + first inference as a standard user under **[v2.1-H]** (own-process `psutil` socket watchdog over PID tree + Python socket guard + local `127.0.0.1` trap port, with native positive control; no admin rights / `OWN-19`). |
| `onnxruntime/transformers/convert_tf_models_to_pytorch.py:58, 60, 162, 170` | `import requests`; `requests.get(...)` | Conversion utility downloads TF checkpoints (`requests` is NOT installed in our minimal closure). | Never import `onnxruntime.transformers`. |
| `onnxruntime/tools/fpa_intb_tune.py:39` | `from urllib.parse import unquote` | URL string parsing only (no socket/HTTP). | Never import `onnxruntime.tools`. |

---

## 5. Static Scan Deny-List (for S-B1 Automated Test)

Our product code under `autorag/` must contain zero calls/imports matching:
- `numpy.lib._datasource`, `DataSource`, `Repository`
- `lxml.ElementInclude`, `lxml.html.html5parser`, `open_http_urllib`
- `etree.parse(` / `etree.fromstring(` / `etree.XML(` without the locked `no_network=True, resolve_entities=False, load_dtd=False, dtd_validation=False, huge_tree=False` parser
- `from_pretrained`
- `enable_telemetry_events`
- `onnxruntime.transformers`, `onnxruntime.tools`
- Pure network clients: `huggingface_hub`, `hf_xet`, `httpx`, `httpcore`, `requests`, `urllib3`, `aiohttp`, `anyio`
