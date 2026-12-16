"""WO-G2-DISC S2: sensitive-column detection and masking (floor, admin add-ons, masker properties)."""

from __future__ import annotations

import hashlib
import random
import unittest

from autorag.engine.config import ConfigService
from autorag.engine.sensitive import SensitivePolicy, build_policy, luhn_valid, normalize_digits

_SVC = ConfigService()
_FLOOR_ONLY = build_policy(_SVC.load(), _SVC)
_ARABIC_PHONE = "".join(chr(0x0660 + int(d)) for d in "01234567890")
_CARD = "4111111111111111"


class FloorTests(unittest.TestCase):
    def test_floor_is_superset_with_empty_admin_lists(self) -> None:
        cfg = _SVC.load()
        self.assertEqual(list(cfg.get("auto_build.sensitive_name_patterns")), [])
        self.assertEqual(list(cfg.get("auto_build.sensitive_value_patterns")), [])
        policy = build_policy(cfg, _SVC)
        self.assertTrue(set(policy.floor_name_tokens) <= set(policy.effective_name_tokens))
        self.assertTrue(set(policy.floor_value_ids) <= set(policy.effective_value_ids))
        floor_ids = set(policy.floor_value_ids)
        for needed in ("email", "bcrypt", "hex_hash", "digit_run"):
            self.assertIn(needed, floor_ids)
        for token in ("password", "email", "phone", "mobile"):
            self.assertIn(token, policy.floor_name_tokens)

    def test_admin_addons_only_add(self) -> None:
        policy = SensitivePolicy(
            floor_name_tokens=["email"],
            admin_name_tokens=["zzfoo"],
            floor_value_patterns={"email": r"[^@\s]+@[^@\s]+"},
            admin_value_patterns=[r"ZZ\d{4}"],
            card_pattern=r"\d{13,19}",
            opaque_id_pattern=r"[A-Z]+\d+",
            value_match_min_share=0.5,
            mask_token="[hidden]",
        )
        self.assertTrue(policy.name_match("zzfoo_x"))
        self.assertTrue(policy.name_match("user_email"))
        self.assertEqual(policy.value_class("ZZ1234"), "admin_value_0")
        self.assertEqual(policy.value_class("a@b.c"), "email")

    def test_name_detection_camel_snake_and_arabic(self) -> None:
        for name in ("pwd_hash", "UserEmail", "mobileNum", "alt_email", "PhoneNo", "كلمة_السر"):
            self.assertTrue(_FLOOR_ONLY.name_match(name), name)
        for name in ("amount", "status_code", "item_id", "category_name"):
            self.assertFalse(_FLOOR_ONLY.name_match(name), name)

    def test_pin_otp_cvv_are_flagged_as_whole_tokens_only(self) -> None:
        for name in ("pin", "user_pin", "otp_code", "cvv", "CardCvv", "loginOtp"):
            self.assertTrue(_FLOOR_ONLY.name_match(name), name)
        for name in ("shipping", "pinned_note", "spinning", "option", "pincode_area"):
            self.assertFalse(_FLOOR_ONLY.name_match(name), name)
        cfg = _SVC.load()
        self.assertTrue({"pin", "otp", "cvv"} <= set(build_policy(cfg, _SVC).floor_whole_tokens))

    def test_arabic_names_with_article_prefixes_and_inside_words(self) -> None:
        for name in ("البريد", "الهاتف", "رقم_الجوال", "كلمة_المرور", "بالهاتف", "والبريد", "البريد_الالكتروني"):
            self.assertTrue(_FLOOR_ONLY.name_match(name), name)
        for name in ("الاسم", "المدينة", "رقم_الطلب", "التاريخ"):
            self.assertFalse(_FLOOR_ONLY.name_match(name), name)

    def test_value_detection_classes(self) -> None:
        sha = hashlib.sha256(b"x").hexdigest()
        bcrypt = "$2b$12$" + "a" * 53
        self.assertEqual(_FLOOR_ONLY.value_class("a.b@example.invalid"), "email")
        self.assertEqual(_FLOOR_ONLY.value_class(sha), "hex_hash")
        self.assertEqual(_FLOOR_ONLY.value_class(bcrypt), "bcrypt")
        self.assertIsNotNone(_FLOOR_ONLY.value_class("+1-555-0100"))
        self.assertIsNotNone(_FLOOR_ONLY.value_class(_ARABIC_PHONE))
        self.assertIsNotNone(_FLOOR_ONLY.value_class(15550100123))
        self.assertIsNone(_FLOOR_ONLY.value_class("hello world"))
        self.assertIsNone(_FLOOR_ONLY.value_class(42))

    def test_card_needs_luhn(self) -> None:
        self.assertTrue(luhn_valid(_CARD))
        self.assertFalse(luhn_valid("4111111111111112"))
        self.assertIsNotNone(_FLOOR_ONLY.value_class(_CARD))
        self.assertIsNone(_FLOOR_ONLY.value_class("4111 1111 1111 1112"))

    def test_classify_column_by_value_share(self) -> None:
        sha = [hashlib.sha256(str(i).encode()).hexdigest() for i in range(10)]
        verdict = _FLOOR_ONLY.classify_column("x_k7", sha)
        self.assertTrue(verdict.sensitive)
        self.assertEqual(verdict.reason, "hex_hash")
        mixed = ["plain"] * 8 + [sha[0], sha[1]]
        self.assertFalse(_FLOOR_ONLY.classify_column("note", mixed).sensitive)
        self.assertTrue(_FLOOR_ONLY.classify_column("email", []).sensitive)
        self.assertFalse(_FLOOR_ONLY.classify_column("note", [None, None]).sensitive)

    def test_opaque_id_rule(self) -> None:
        codes = [f"C{i:06d}" for i in range(50)]
        self.assertTrue(_FLOOR_ONLY.is_opaque_id_column(codes, 0.9))
        self.assertFalse(_FLOOR_ONLY.is_opaque_id_column(codes[:5] * 10, 0.9))
        self.assertFalse(_FLOOR_ONLY.is_opaque_id_column(["open", "closed"] * 10, 0.9))
        self.assertFalse(_FLOOR_ONLY.is_opaque_id_column([], 0.9))

    def test_normalize_digits_keeps_length(self) -> None:
        self.assertEqual(normalize_digits(_ARABIC_PHONE), "01234567890")
        self.assertEqual(len(normalize_digits(_ARABIC_PHONE)), len(_ARABIC_PHONE))


class MaskerTests(unittest.TestCase):
    def test_whole_value_and_null(self) -> None:
        token = _FLOOR_ONLY.mask_value("secret", whole=True)
        self.assertNotIn("secret", str(token))
        self.assertIsNone(_FLOOR_ONLY.mask_value(None, whole=True))

    def test_mask_known_sees_arabic_indic_digits_and_keeps_other_text(self) -> None:
        code = "C000" + "123"
        arabic = "C000" + "".join(chr(0x0660 + int(d)) for d in "123")
        out = _FLOOR_ONLY.mask_known(f"see {arabic} and {code} but not C0009999", [code])
        self.assertNotIn(arabic, out)
        self.assertNotIn(code, out)
        self.assertIn("C0009999", out)
        self.assertEqual(out.count("[hidden]"), 2)

    def test_substrings_masked_in_free_text(self) -> None:
        text = f"call {_ARABIC_PHONE} or mail jo.doe@example.invalid card {_CARD} hash {hashlib.sha1(b'x').hexdigest()}"
        out = _FLOOR_ONLY.mask_text(text)
        for leak in (_ARABIC_PHONE, "jo.doe@example.invalid", _CARD, hashlib.sha1(b"x").hexdigest()):
            self.assertNotIn(leak, out)
        self.assertTrue(out.startswith("call "))

    def test_property_masker_never_leaks_seeded_random(self) -> None:
        # stdlib seeded random (hypothesis is not installed and no new dependency is allowed).
        rng = random.Random(20261216)
        words = ["alpha", "beta", "order", "note", "x", "-", ",", " "]
        for _ in range(300):
            email = f"u{rng.randrange(10**6)}@host{rng.randrange(99)}.example.invalid"
            digits = "".join(rng.choice("0123456789") for _ in range(rng.randrange(9, 16)))
            digits = "".join(chr(0x0660 + int(d)) if rng.random() < 0.3 else d for d in digits)
            sha = hashlib.sha256(str(rng.random()).encode()).hexdigest()
            parts = [rng.choice(words) for _ in range(5)] + [email, digits, sha]
            rng.shuffle(parts)
            text = " ".join(parts)
            out = _FLOOR_ONLY.mask_text(text)
            self.assertNotIn(email, out)
            self.assertNotIn(digits, out)
            self.assertNotIn(sha, out)
            self.assertEqual(_FLOOR_ONLY.mask_text(out), out)
            self.assertLessEqual(len(out.split()), len(text.split()))


if __name__ == "__main__":
    unittest.main()
