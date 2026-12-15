# WO-G1-REUSE — Replace custom code with maintained libraries; clean the engine package

Status: v1 (PM Opus, 2026-12-15). Tier: Normal. Needs a plan review and a PM stamp before work starts (OWN-20).

## 0. Authority
- Parent PM session ruling, 2026-12-15 (verbatim key points):
  - "open a small work order, WO-G1-REUSE (Normal tier, with its own stamp)";
  - "Items a and b must land BEFORE the live SQL proof runs, so that the proof tests the final code";
  - "Per the owner rule, none of this involves the owner".
- Source: the reuse report G1-REUSE-REPORT.md (agy Neon), which flags tds_tls.py, pack_validator.py, test_literal_scan.py and the missing REUSE_MAP rows.
- Base commit: 7a9cb0d.

## 1. Items
- **a. TLS hostname check → a maintained library (tds_tls.py).**
  - PM decision: use `cryptography.x509.verification` (pyca, already staged: cryptography 51.0.1, Apache-2.0/BSD).
    - Build the verifier with `PolicyBuilder().store(Store([ca_cert])).time(now)`.
    - Use `.build_server_verifier(DNSName(host) or IPAddress(ip))`, then `.verify(leaf, intermediates)`.
    - It implements RFC 5280 path validation and RFC 6125 name matching: SAN only, no CN fallback, IP SAN, and proper wildcard rules.
  - Why not `service_identity`: it is not staged. It would need a new download plus licence/SHA staging and new transitive deps (attrs, pyasn1, pyasn1-modules), and pyca's own verifier covers the same RFC 6125 rules with zero new dependencies.
  - The parent named OpenSSL X509_check_host as the other option; pyOpenSSL 26.5.1 exposes it only via private `_lib`, so it is rejected.
  - Wire it inside the pyOpenSSL verify callback / post-handshake check used by `connect_tds_tls` and the `_scoped_pytds_tls_compat` bridge. Delete the custom RFC 6125/IDNA matcher entirely.
  - Hostnames go through `idna` 3.22 (already staged) where needed.
  - Every existing negative test must still FAIL the connection, each with the same refusal message ID:
    - wrong name;
    - wildcard misuse (multi-label, partial-label, public-suffix style);
    - IP vs DNS mismatch;
    - missing SAN with a CN that matches;
    - untrusted CA;
    - expired certificate.
  - Add a test that the module no longer contains a hand-written matcher: there must be no own wildcard/label-splitting logic, checked by grep for the old function names.
- **b. Move test-only TDS server code out of the engine.**
  - Move `LoopbackTdsTlsServer`, the ephemeral CA/cert generator used only by tests and proofs, and the socket byte-counter test helpers from `autorag/engine/tds_tls.py` to `autorag/testsupport/tds_fixtures.py`. That is a new package, imported by tests and proofs only.
  - Engine code keeps only product code. The S1 `TdsTlsStreamCounter` stays in the engine, since it is product code used by the forwarder.
  - Do the same for any proof helper embedded in the engine that the reuse report flagged: `evaluate_soak_pass_marks` and `run_engine_self_halt_worker` in egress_guard.py.
  - Add a guard test: walk `autorag/engine/**/*.py` with AST; no module may import `autorag.testsupport`, `autorag.tests` or `autorag.proofs`.
  - Update all imports in tests and proofs. Behaviour is unchanged, and all proofs must still PASS.
- **c. pack_validator.py: structure checks → pydantic.**
  - Express the domain-pack structure (required keys, types, enums, nested lists) as pydantic 2.14.4 models (already a dependency). `validate_pack` keeps its public signature and its error messages (message IDs) unchanged.
  - Keep custom code only for the formula tokenizer/parentheses/additivity checks and the plugin SHA-256 loader check; each gets a one-line justification comment pointing at REUSE_MAP.
  - All existing pack_validator tests must pass unchanged.
- **d. REUSE_MAP.md rows.**
  - Add or adjust rows for: pyyaml 6.0.4 (MIT), packaging 26.4, cryptography 51.0.1 (incl. `x509.verification`), idna 3.22, pydantic (pin 2.14.4).
  - Add rows for the custom pieces:
    - the test-only literal scanner (OWN-10 governance; custom because no maintained tool checks "settings-first" literals; test-only, never shipped);
    - `pack_validator` formula logic (domain-specific);
    - the manifest/licence verifier (D-REUSE-02);
    - the `autorag/testsupport` fake TDS server (test-only).
  - Each row states the reuse decision and why.

## 2. Order and dependency
- a + b land first and are reviewed, BEFORE WO-G1-SQL S2/S3, because the v4 bridge reuses the moved fake-server code from `autorag/testsupport`. c + d may follow in the same WO.
- WO-G1-SQL S1 (988434f, 7a9cb0d) is built on the current tds_tls.py. Item a must keep S1's tests green, including the A3 config guard and the A1 counter.

## 3. Proof commands
- Full suite.
- The 4 existing proofs plus `prove_g1_live_sql` (still LIVE_SQL_NOT_CONFIGURED).
- Restamp / check_kit only if a kit file changes.
- `git status` empty at the end.

## 4. Review
- Normal tier: worker agy Hydrogen → 1 auditor from another family → 1 rebuttal round → PM judge.
- Item a is security code, so its audit cites a test for every negative case.

## 5. v2 binding amendments (plan review claude-alt Sonnet: FAIL; all findings accepted). These override §1–§4 where they conflict.
- **V1 Fixture first.** Step 1 of item a upgrades the test-certificate generator before the matcher is swapped:
  - CA certificate: BasicConstraints(ca) + SubjectKeyIdentifier + KeyUsage(key_cert_sign, crl_sign).
  - Leaf certificate: SAN + AuthorityKeyIdentifier + KeyUsage(digitalSignature, keyEncipherment) + EKU serverAuth.
  - All existing proofs must pass on the upgraded certificates with the OLD matcher. Only then is the matcher swapped.
- **V2 Hook point (PM decision).**
  - OpenSSL keeps doing chain, expiry and CA verification as today (pytds `load_verify_locations`/`verify_cb`).
  - The name check is replaced by a full `cryptography.x509.verification` server verifier run on the peer chain taken from `conn.get_peer_cert_chain()`: leaf plus intermediates, with the injected CA as the store. This is done inside the existing scoped `_scoped_pytds_tls_compat` patch by wrapping the pytds TLS establish step, so the verifier receives the connection.
  - Both failure classes map to the existing refusal message IDs. A new message covers "certificate does not meet RFC 5280 profile (missing required extension)", with plain-English text and added to strings.en.yaml.
- **V3 Strict profile policy.** Product policy stays strict: a self-signed or non-RFC-5280 server certificate (for example the SQL Server default self-signed one) is REFUSED with that new message. There is no relaxation flag in G1, consistent with the carried item "OWNER-SQL-01 needs SAN certificates". A test covers a self-signed leaf used as its own anchor, which must be refused with the new message.
- **V4 Tests.** Every negative test gets a paired positive control in the same fixture and asserts the intended failure reason (the exception text or message ID names the specific cause).
  - Cases: wrong name; untrusted CA with a matching name; wildcard multi-label, partial-label and `*.com`; bare apex vs `*.x`; IP SAN success; IP vs DNS mismatch; IPv6 literal; trailing-dot host; uppercase host or SAN; U-label host vs A-label SAN; expired; missing SAN with a matching CN; positive with an intermediate CA chain.
  - idna A-label encoding before `DNSName` is mandatory.
- **V5 No hand-written matcher.** An AST check on tds_tls.py: no function in the TLS name-validation path may contain `"*"` literals or `.split(".")` label logic. The old function names are also grepped. Renamed copies are caught by the AST rule.
- **V6 Move safety.**
  - A grep gate: no reference remains to the moved names under `autorag.engine.tds_tls`. Check at least prove_g1_c3_company_api, prove_g1_live_sql, prove_off_fwd_016, prove_oi35_pytds_tls, test_c3_company_api, test_oi35_pytds_tls and test_zero_egress, plus a repo-wide grep.
  - `autorag/testsupport/` gets an `__init__.py` and is EXCLUDED from packaging (pyproject `exclude`). Verify that CI test discovery still finds the same test count (+ new tests).
- **V7 Literal scan scope.** test_literal_scan keeps scanning `autorag/engine` only. `autorag/testsupport` is test-only and documented as exempt in REUSE_MAP, the same as tests.
- **V8 Split.** Item c (pack_validator → pydantic) is REMOVED from this WO and becomes a separate later WO, WO-G1-REUSE-C, with its own stamp; it is not needed before the live SQL proof. This WO = a + b + d.
- **V9 Proof commands add** `restamp_kit.py`, `build_v64_bundle.py --check` and `check_kit.py`, because REUSE_MAP and strings.en.yaml are kit files.
