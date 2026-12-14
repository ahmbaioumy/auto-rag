"""Unit tests for offline loopback llama-server proof (WO-G0 Step 6)."""

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

from autorag.proofs import prove_llm_loopback as llm_mod


class TestLlmLoopback(unittest.TestCase):
    def test_rejects_non_loopback_host(self):
        for bad_url in ("http://0.0.0.0:8080", "http://192.168.1.10:8080", "https://example.com/v1"):
            with self.assertRaises(llm_mod.LlmLoopbackError) as ctx:
                llm_mod.validate_loopback_endpoint(bad_url)
            self.assertIn("OFF-HOST-007", str(ctx.exception))

        # 127.0.0.1 passes
        llm_mod.validate_loopback_endpoint("http://127.0.0.1:18080/v1/chat/completions")

    def test_build_offline_env_strips_proxies_and_forces_offline(self):
        base = {"PATH": "C:\\Windows", "HTTP_PROXY": "http://proxy:8080", "HTTPS_PROXY": "http://proxy:8080", "ALL_PROXY": "socks5://p"}
        cleaned = llm_mod.build_offline_env(base)
        self.assertEqual(cleaned["HF_HUB_OFFLINE"], "1")
        self.assertEqual(cleaned["TRANSFORMERS_OFFLINE"], "1")
        self.assertEqual(cleaned["PIP_NO_INDEX"], "1")
        self.assertEqual(cleaned["NO_PROXY"], "*")
        self.assertNotIn("HTTP_PROXY", cleaned)
        self.assertNotIn("HTTPS_PROXY", cleaned)
        self.assertNotIn("ALL_PROXY", cleaned)

    def test_pre_load_gguf_sha256_check_detects_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "model.gguf"
            p.write_bytes(b"good-gguf")
            good_sha = hashlib.sha256(b"good-gguf").hexdigest().upper()
            self.assertTrue(llm_mod.verify_gguf_sha256(p, good_sha))

            p.write_bytes(b"bad-gguf!")
            with self.assertRaises(llm_mod.LlmLoopbackError) as ctx:
                llm_mod.verify_gguf_sha256(p, good_sha)
            self.assertIn("OFF-CHK-006", str(ctx.exception))

    def test_parse_json_schema_response(self):
        raw_content = '{"intent": "metric_query", "confidence": "high"}'
        parsed = llm_mod.parse_json_schema_content(raw_content, required_keys={"intent", "confidence"})
        self.assertEqual(parsed["intent"], "metric_query")
        self.assertEqual(parsed["confidence"], "high")

        with self.assertRaises(llm_mod.LlmLoopbackError):
            llm_mod.parse_json_schema_content("not json", required_keys={"intent"})


if __name__ == "__main__":
    unittest.main()
