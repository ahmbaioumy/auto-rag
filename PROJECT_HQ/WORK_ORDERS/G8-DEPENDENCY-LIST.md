# G8 early slice dependency gate (UNTESTED)

Scope: inspect only the `Lib/site-packages` listing in the shipped Python at `C:\Users\lenovo\Desktop\Auto_RAG\autorag_staging\python`. This is a listing check, not proof of distributable wheel staging or runtime importability.

## Present in shipped Python

| UI role | Listing evidence | Result |
|---|---|---|
| Web server | `h11` and HTTP client packages are listed; no ASGI server/framework is listed | No web server found |
| Templates | No Jinja2 or other template package is listed | No template engine found |
| Static assets | No htmx distribution or app UI assets appear in the package listing | No UI asset found |
| Basic rendering | Python standard library provides HTML escaping and file reads | Sufficient for this early renderer, not a web server |

Other UI-related closure entries named in the approved plan are absent: `fastapi`, `uvicorn`, `starlette`, `jinja2`, `markupsafe`, `python-multipart`, and `click`. `h11` is present (`h11-0.16.0.dist-info`); it is only a protocol dependency and does not provide a web server. `openpyxl` is also absent, but Excel export is outside this rendering slice.

## Missing dependency proposals (not approved, not downloaded)

No exact version has been selected. Exact wheel byte size and SHA-256 are therefore unresolved. The plan names these components but does not freeze package versions. Licence labels below are expected upstream families from the plan and require verification against the chosen release.

| Package | Role | Version | Licence | Wheel size | SHA-256 source |
|---|---|---|---|---|---|
| fastapi | ASGI web framework | TBD by owner | Expected MIT; verify | TBD | PyPI JSON `urls[].digests.sha256` for exact Windows-compatible artifact; verify downloaded wheel bytes |
| uvicorn | ASGI server | TBD by owner | Expected BSD-3-Clause; verify | TBD | PyPI JSON `urls[].digests.sha256` for exact Windows-compatible artifact; verify downloaded wheel bytes |
| starlette | FastAPI runtime dependency | TBD by owner | Expected BSD-3-Clause; verify | TBD | PyPI JSON `urls[].digests.sha256` for exact wheel; verify downloaded wheel bytes |
| jinja2 | Template engine | TBD by owner | Expected BSD-3-Clause; verify | TBD | PyPI JSON `urls[].digests.sha256` for exact wheel; verify downloaded wheel bytes |
| markupsafe | Jinja2 dependency | TBD by owner | Expected BSD-3-Clause; verify | TBD | PyPI JSON `urls[].digests.sha256` for exact wheel; verify downloaded wheel bytes |
| python-multipart | Form parsing | TBD by owner | Expected Apache-2.0; verify | TBD | PyPI JSON `urls[].digests.sha256` for exact wheel; verify downloaded wheel bytes |
| click | Uvicorn dependency | TBD by owner | Expected BSD-3-Clause; verify | TBD | PyPI JSON `urls[].digests.sha256` for exact wheel; verify downloaded wheel bytes |
| htmx (vendored file) | Browser interactions | TBD by owner | TBD; verify upstream licence | TBD | Upstream release asset digest or owner-computed SHA-256 of reviewed vendored bytes |

Renderer code in this slice uses only the standard library. No missing package blocks the pure page rendering functions. A runnable HTTP app remains open because no server stack is staged and this slice cannot update the manifest or requirements files.
