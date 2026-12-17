"""WO-G3-KNOW S2 item 2: formula AST allow-list, named derived measures, row-ratio flag, canonical hash (SC 10.4; C1, C8)."""

from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path

import sqlglot
import yaml

from autorag.engine import formula_ast as fa
from autorag.engine import knowledge_model as km
from autorag.engine.config import ConfigError, ConfigService, get_message
from autorag.testsupport import g3_netguard

_G3_DIR = Path(__file__).resolve().parent / "fixtures" / "g3"
_PACK = _G3_DIR / "neutral_pack"
_GUARD: object | None = None

_MEASURES = frozenset(
    {
        "sales_amount", "returns_amount", "transactions", "shipping_fee", "line_amount", "quantity", "unit_price",
        "buyers", "balance", "target_amount", "requested", "fulfilled", "core_amount", "NET_SALES", "Sales",
    }
)
_DIMS = frozenset({"status", "region", "channel", "segment", "buyer_code", "core_day", "core_region", "core_status"})


def setUpModule() -> None:
    global _GUARD
    _GUARD = g3_netguard.sockets_blocked()
    _GUARD.__enter__()  # type: ignore[attr-defined]


def tearDownModule() -> None:
    _GUARD.__exit__(None, None, None)  # type: ignore[attr-defined]


def _check(text: str, **kw: object) -> fa.FormulaCheck:
    kw.setdefault("measures", _MEASURES)
    kw.setdefault("dimensions", _DIMS)
    return fa.check_formula(text, **kw)  # type: ignore[arg-type]


class TestAllowedForms(unittest.TestCase):
    def assertOk(self, text: str, **kw: object) -> fa.FormulaCheck:
        res = _check(text, **kw)
        self.assertTrue(res.ok, f"{text!r}: {res.reason}")
        self.assertIsNotNone(res.formula_hash)
        return res

    def test_bare_measure_id_is_a_whole_formula(self) -> None:
        res = self.assertOk("sales_amount")
        self.assertEqual(res.ast, {"t": "col", "n": "sales_amount"})
        self.assertEqual(res.referenced, ("sales_amount",))

    def test_every_listed_aggregate_and_function(self) -> None:
        for text in (
            "SUM(sales_amount)", "COUNT(sales_amount)", "AVG(sales_amount)", "MIN(sales_amount)", "MAX(sales_amount)",
            "ABS(sales_amount - returns_amount)", "SUM(ABS(sales_amount - returns_amount))",
            "NULLIF(sales_amount, 0)", "COALESCE(sales_amount, 0)", "COALESCE(sales_amount, returns_amount, 0)",
            "CAST(sales_amount AS DOUBLE)", "CAST(sales_amount AS INT)", "CAST(sales_amount AS DECIMAL)",
        ):
            self.assertOk(text)

    def test_arithmetic_parentheses_and_unary_minus(self) -> None:
        for text in (
            "sales_amount + returns_amount", "sales_amount - returns_amount", "sales_amount * 2", "sales_amount / transactions",
            "(sales_amount - returns_amount) / (transactions + 1)", "-sales_amount + 1.5", "SUM(sales_amount) / SUM(requested)",
        ):
            self.assertOk(text)

    def test_count_distinct_over_a_dimension_or_measure(self) -> None:
        res = self.assertOk("COUNT(DISTINCT buyer_code)")
        self.assertEqual(res.ast["n"], "COUNT")
        self.assertOk("COUNT(DISTINCT buyers)")

    def test_case_on_dimensions_with_every_comparison(self) -> None:
        for op in ("=", "<>", "<", "<=", ">", ">="):
            self.assertOk(f"SUM(CASE WHEN returns_amount {op} 0 THEN 1 ELSE 0 END)")
        self.assertOk("SUM(CASE WHEN status = 'booked' THEN sales_amount ELSE 0 END)")
        self.assertOk("SUM(CASE WHEN region = 'east' AND status = 'booked' OR core_day = 29 THEN core_amount ELSE 0 END)")

    def test_nested_case(self) -> None:
        self.assertOk(
            "SUM(CASE WHEN status = 'booked' THEN CASE WHEN returns_amount > 0 THEN sales_amount - returns_amount "
            "ELSE sales_amount END ELSE 0 END)"
        )

    def test_nullif_cast_division_form_of_sc_10_5(self) -> None:
        self.assertOk("CAST(SUM(fulfilled) AS DOUBLE) / NULLIF(CAST(SUM(requested) AS DOUBLE), 0)")

    def test_where_predicate_allows_comparisons(self) -> None:
        res = self.assertOk("AVG(fulfilled / requested)", where="requested > 0")
        self.assertIsNotNone(res.where_ast)
        bad = _check("AVG(fulfilled / requested)", where="requested + 1")
        self.assertFalse(bad.ok)
        self.assertEqual(bad.reason, fa.REASON_NOT_A_PREDICATE)

    def test_named_derived_measure_uses_the_name_as_subject(self) -> None:
        res = self.assertOk("NET_SALES = sales_amount - returns_amount")
        self.assertEqual(res.subject, "NET_SALES")
        plain = self.assertOk("sales_amount - returns_amount")
        self.assertIsNone(plain.subject)
        self.assertEqual(res.ast, plain.ast)
        self.assertEqual(res.formula_hash, plain.formula_hash)

    def test_assignment_name_must_be_a_plain_identifier(self) -> None:
        res = _check("status = 'booked'")
        self.assertFalse(res.ok)


class TestRefusedForms(unittest.TestCase):
    def assertRefused(self, text: str, reason: str, **kw: object) -> None:
        res = _check(text, **kw)
        self.assertFalse(res.ok, text)
        self.assertEqual(res.reason, reason, text)
        self.assertTrue(res.message)
        self.assertIsNone(res.formula_hash)

    def test_nested_aggregate(self) -> None:
        self.assertRefused("SUM(AVG(sales_amount))", fa.REASON_NESTED_AGGREGATE)
        self.assertRefused("MAX(SUM(sales_amount) / SUM(requested))", fa.REASON_NESTED_AGGREGATE)

    def test_raw_sql(self) -> None:
        self.assertRefused("(SELECT MAX(sales_amount) FROM daily_sales)", fa.REASON_RAW_SQL)
        self.assertRefused("SELECT 1", fa.REASON_RAW_SQL)
        self.assertRefused("sales_amount; DROP TABLE x", fa.REASON_PARSE_ERROR)

    def test_unknown_function_and_unknown_identifier(self) -> None:
        self.assertRefused("LOWER(sales_amount)", fa.REASON_FUNCTION_NOT_ALLOWED)
        self.assertRefused("SUM(not_declared)", fa.REASON_UNKNOWN_IDENTIFIER)
        self.assertRefused("SUM(sales_amount) + other.x", fa.REASON_QUALIFIED_NAME)

    def test_declared_parameter_is_a_listed_reason_not_a_measure(self) -> None:
        self.assertRefused("sales_amount * target_rate", fa.REASON_PARAMETER_REFERENCE, parameters=frozenset({"target_rate"}))

    def test_comparison_only_inside_case_or_where(self) -> None:
        self.assertRefused("sales_amount > 0", fa.REASON_COMPARISON_OUTSIDE_PREDICATE)
        self.assertRefused("SUM(sales_amount > 0)", fa.REASON_COMPARISON_OUTSIDE_PREDICATE)

    def test_dimension_only_inside_a_predicate_or_count_distinct(self) -> None:
        self.assertRefused("SUM(status)", fa.REASON_DIMENSION_OUTSIDE_PREDICATE)

    def test_string_literal_only_inside_a_comparison(self) -> None:
        self.assertRefused("sales_amount + 'x'", fa.REASON_STRING_LITERAL)

    def test_aggregate_inside_a_predicate_is_refused(self) -> None:
        self.assertRefused("SUM(CASE WHEN SUM(sales_amount) > 0 THEN 1 ELSE 0 END)", fa.REASON_NESTED_AGGREGATE)
        self.assertRefused("sales_amount", fa.REASON_AGGREGATE_IN_PREDICATE, where="SUM(sales_amount) > 0")

    def test_cast_to_a_non_numeric_type(self) -> None:
        self.assertRefused("CAST(sales_amount AS VARCHAR)", fa.REASON_CAST_NOT_NUMERIC)

    def test_star_window_and_simple_case(self) -> None:
        self.assertRefused("COUNT(*)", fa.REASON_STAR)
        self.assertRefused("SUM(sales_amount) OVER (PARTITION BY region)", fa.REASON_UNSUPPORTED_NODE)
        self.assertRefused("CASE status WHEN 'a' THEN 1 ELSE 0 END", fa.REASON_UNSUPPORTED_NODE)

    def test_empty_and_unparseable(self) -> None:
        self.assertRefused("", fa.REASON_EMPTY)
        self.assertRefused("   ", fa.REASON_EMPTY)
        self.assertRefused("SUM(", fa.REASON_PARSE_ERROR)

    def test_quoted_identifier(self) -> None:
        self.assertRefused('SUM("sales_amount")', fa.REASON_QUOTED_IDENTIFIER)

    def test_refusal_message_names_the_formula_item_and_never_raises(self) -> None:
        res = _check("SUM(not_declared)")
        text = fa.refusal_message("K1", res)
        self.assertIn("K1", text)


class TestPlainRefusalMessages(unittest.TestCase):
    _REASONS = sorted(v for k, v in vars(fa).items() if k.startswith("REASON_") and isinstance(v, str))
    _M = frozenset({"a", "b"})

    def test_every_reason_has_its_own_plain_message_without_the_raw_code(self) -> None:
        self.assertEqual(sorted(fa.REFUSAL_MESSAGES), self._REASONS)
        self.assertEqual(len(set(fa.REFUSAL_MESSAGES.values())), len(self._REASONS))
        for reason in self._REASONS:
            text = get_message(fa.REFUSAL_MESSAGES[reason], kpi_id="K1", ident="zz")
            self.assertNotIn(reason, text)
            self.assertNotRegex(text, r"[A-Z]{3,}_[A-Z_]+")
            self.assertIn("K1", text)

    def test_refusal_message_and_the_result_message_use_the_plain_text(self) -> None:
        res = fa.check_formula("SUM(AVG(a))", measures=self._M)
        self.assertEqual(res.reason, fa.REASON_NESTED_AGGREGATE)
        self.assertNotIn(fa.REASON_NESTED_AGGREGATE, res.message)
        self.assertNotIn(fa.REASON_NESTED_AGGREGATE, fa.refusal_message("K1", res))
        self.assertIn("K1", fa.refusal_message("K1", res))

    def test_the_unknown_name_and_the_function_name_are_still_shown(self) -> None:
        unknown = fa.check_formula("SUM(nope_nope)", measures=self._M)
        self.assertIn("nope_nope", fa.refusal_message("K1", unknown))
        self.assertNotIn("UNKNOWN_IDENTIFIER", fa.refusal_message("K1", unknown))


class TestRowRatioAverage(unittest.TestCase):
    def test_average_of_row_ratios_is_flagged_and_non_additive(self) -> None:
        for text in ("AVG(ABS(sales_amount - returns_amount) / transactions)", "AVG(fulfilled / requested)"):
            res = _check(text)
            self.assertTrue(res.ok, text)
            self.assertTrue(res.row_ratio_average, text)
            self.assertEqual(res.additivity, "non_additive")

    def test_sum_over_sum_and_plain_average_are_not_flagged(self) -> None:
        for text in ("SUM(fulfilled) / SUM(requested)", "AVG(sales_amount)", "SUM(ABS(sales_amount - returns_amount)) / SUM(transactions)"):
            res = _check(text)
            self.assertTrue(res.ok, text)
            self.assertFalse(res.row_ratio_average, text)
            self.assertIsNone(res.additivity, text)

    def test_the_formula_is_never_rewritten_to_sum_over_sum(self) -> None:
        res = _check("AVG(fulfilled / requested)")
        self.assertEqual(res.ast["n"], "AVG")


class TestCanonicalHash(unittest.TestCase):
    def test_hash_is_sha256_of_the_documented_canonical_input(self) -> None:
        res = _check("SUM(sales_amount)")
        self.assertEqual(res.ast, {"t": "fn", "n": "SUM", "a": [{"t": "col", "n": "sales_amount"}]})
        expected = hashlib.sha256(
            json.dumps(
                {"ast": res.ast, "dialect": "tsql", "sqlglot_version": sqlglot.__version__, "where": None},
                sort_keys=True, separators=(",", ":"), ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()
        self.assertEqual(res.formula_hash, expected)
        self.assertEqual((res.dialect, res.sqlglot_version), ("tsql", sqlglot.__version__))

    def test_hash_is_stable_across_whitespace_case_of_keywords_and_redundant_parentheses(self) -> None:
        base = _check("SUM(sales_amount - returns_amount) / SUM(transactions)").formula_hash
        for text in (
            "SUM( sales_amount-returns_amount )/SUM(transactions)",
            "sum(sales_amount - returns_amount) / sum(transactions)",
            "(SUM((sales_amount - returns_amount))) / (SUM(transactions))",
            "SUM(sales_amount - returns_amount)\n  /\n  SUM(transactions)",
        ):
            self.assertEqual(_check(text).formula_hash, base, text)

    def test_layout_means_whitespace_and_keyword_case_only_hash_is_structural(self) -> None:
        """Layout = whitespace and keyword case only; the hash is of the parsed structure, not of the text."""
        a = "SUM(CASE WHEN status = 'booked' THEN CASE WHEN returns_amount > 0 THEN sales_amount ELSE 0 END ELSE 0 END)"
        b = (
            "SUM(CASE\n  WHEN status = 'booked'\n  THEN (CASE WHEN returns_amount > 0\n       THEN sales_amount\n       ELSE 0 END)\n"
            "  ELSE 0\nEND)"
        )
        self.assertEqual(_check(a).formula_hash, _check(b).formula_hash)

    def test_nullif_second_argument_is_hashed_walked_and_checked(self) -> None:
        self.assertNotEqual(_check("sales_amount / NULLIF(transactions, 0)").formula_hash, _check("sales_amount / NULLIF(transactions, 1)").formula_hash)
        res = _check("sales_amount / NULLIF(transactions, nope)")
        self.assertFalse(res.ok)
        self.assertEqual(res.reason, fa.REASON_UNKNOWN_IDENTIFIER)
        res = _check("sales_amount / NULLIF(transactions, SUM(AVG(requested)))")
        self.assertFalse(res.ok)
        self.assertEqual(res.reason, fa.REASON_NESTED_AGGREGATE)
        res = _check("SUM(NULLIF(transactions, SUM(requested)))")
        self.assertEqual(res.reason, fa.REASON_NESTED_AGGREGATE)

    def test_coalesce_every_argument_is_hashed_and_checked(self) -> None:
        self.assertNotEqual(_check("COALESCE(sales_amount, returns_amount, 0)").formula_hash, _check("COALESCE(sales_amount, returns_amount, 1)").formula_hash)
        self.assertEqual(_check("COALESCE(sales_amount, nope, 0)").reason, fa.REASON_UNKNOWN_IDENTIFIER)

    def test_cast_type_parameters_are_hashed(self) -> None:
        a = _check("CAST(sales_amount AS DECIMAL(10, 2))").formula_hash
        b = _check("CAST(sales_amount AS DECIMAL(18, 4))").formula_hash
        self.assertIsNotNone(a)
        self.assertNotEqual(a, b)

    def test_default_config_cache_is_keyed_by_content_hash(self) -> None:
        self.assertFalse(hasattr(fa._default_config, "cache_info"))
        first = fa._default_config()
        self.assertIs(fa._default_config(), first)
        fa._CONTEXT.clear()
        self.assertIsNot(fa._default_config(), first)

    def test_commutative_operands_hash_alike_but_ordered_ones_do_not(self) -> None:
        self.assertEqual(_check("sales_amount + returns_amount").formula_hash, _check("returns_amount + sales_amount").formula_hash)
        self.assertEqual(_check("sales_amount * 2").formula_hash, _check("2 * sales_amount").formula_hash)
        self.assertNotEqual(_check("sales_amount - returns_amount").formula_hash, _check("returns_amount - sales_amount").formula_hash)
        self.assertNotEqual(_check("sales_amount / transactions").formula_hash, _check("transactions / sales_amount").formula_hash)

    def test_any_operand_change_gives_a_new_hash(self) -> None:
        seen = {
            _check(t).formula_hash
            for t in ("SUM(sales_amount)", "SUM(returns_amount)", "AVG(sales_amount)", "MAX(sales_amount)", "SUM(sales_amount) + 1")
        }
        self.assertEqual(len(seen), 5)

    def test_literal_type_and_digits_are_kept(self) -> None:
        self.assertNotEqual(_check("sales_amount * 1").formula_hash, _check("sales_amount * 1.0").formula_hash)
        self.assertNotEqual(_check("sales_amount * 1.0").formula_hash, _check("sales_amount * 1.00").formula_hash)
        self.assertNotEqual(_check("sales_amount * 10").formula_hash, _check("sales_amount * 100").formula_hash)

    def test_identifiers_keep_their_case(self) -> None:
        self.assertNotEqual(_check("SUM(Sales)").formula_hash, _check("SUM(sales_amount)").formula_hash)
        with_case = fa.check_formula("SUM(Sales)", measures=frozenset({"Sales", "sales"}), dimensions=frozenset())
        lower = fa.check_formula("SUM(sales)", measures=frozenset({"Sales", "sales"}), dimensions=frozenset())
        self.assertTrue(with_case.ok and lower.ok)
        self.assertNotEqual(with_case.formula_hash, lower.formula_hash)

    def test_a_different_case_of_a_declared_name_is_unknown(self) -> None:
        res = _check("SUM(SALES_AMOUNT)")
        self.assertFalse(res.ok)
        self.assertEqual(res.reason, fa.REASON_UNKNOWN_IDENTIFIER)

    def test_dialect_is_part_of_the_hash_and_is_recorded(self) -> None:
        t = _check("SUM(sales_amount)", dialect="tsql")
        s = _check("SUM(sales_amount)", dialect="sqlite")
        self.assertEqual((t.dialect, s.dialect), ("tsql", "sqlite"))
        self.assertEqual(t.ast, s.ast)
        self.assertNotEqual(t.formula_hash, s.formula_hash)
        self.assertEqual(s.sqlglot_version, sqlglot.__version__)

    def test_dialect_comes_from_config_when_not_given(self) -> None:
        svc = ConfigService()
        cfg = svc.load()
        self.assertEqual(_check("SUM(sales_amount)", config=cfg).dialect, "tsql")
        sqlite_cfg = cfg.model_copy(update={"knowledge": cfg.knowledge.model_copy(update={"formula_dialect": "sqlite"})})
        self.assertEqual(_check("SUM(sales_amount)", config=sqlite_cfg).dialect, "sqlite")

    def test_where_is_part_of_the_hash(self) -> None:
        a = _check("AVG(fulfilled / requested)")
        b = _check("AVG(fulfilled / requested)", where="requested > 0")
        self.assertNotEqual(a.formula_hash, b.formula_hash)

    def test_unsupported_dialect_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            _check("SUM(sales_amount)", dialect="oracle")


class TestAllowedFunctionSetCanOnlyNarrow(unittest.TestCase):
    def test_default_set_equals_the_schema_superset(self) -> None:
        svc = ConfigService()
        cfg = svc.load()
        self.assertEqual(fa.resolve_allowed_functions(cfg, svc), frozenset(svc.schema_allowed("knowledge.formula_allowed_functions")))

    def test_narrowed_set_refuses_a_removed_function(self) -> None:
        res = _check("COUNT(sales_amount)", allowed_functions=frozenset({"SUM", "AVG"}))
        self.assertFalse(res.ok)
        self.assertEqual(res.reason, fa.REASON_FUNCTION_NOT_ALLOWED)
        self.assertTrue(_check("SUM(sales_amount)", allowed_functions=frozenset({"SUM"})).ok)

    def test_a_removed_function_blocks_cast_nullif_coalesce_abs_the_same_way(self) -> None:
        only_sum = frozenset({"SUM"})
        for text in ("ABS(sales_amount)", "NULLIF(sales_amount, 0)", "COALESCE(sales_amount, 0)", "CAST(sales_amount AS INT)"):
            res = _check(text, allowed_functions=only_sum)
            self.assertEqual(res.reason, fa.REASON_FUNCTION_NOT_ALLOWED, text)

    def test_a_name_outside_the_schema_superset_is_refused_not_added(self) -> None:
        svc = ConfigService()
        with self.assertRaises(ConfigError):
            fa.resolve_allowed_functions(None, svc, requested=("SUM", "LOWER"))
        with self.assertRaises(ConfigError):
            _check("LOWER(sales_amount)", allowed_functions=frozenset({"SUM", "LOWER"}))

    def test_config_with_a_name_outside_the_superset_is_rejected_on_load_and_save(self) -> None:
        import tempfile

        svc = ConfigService()
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ConfigError):
                svc.save({"knowledge": {"formula_allowed_functions": ["SUM", "LOWER"]}}, target_path=Path(tmp) / "u.yaml")
            ok = svc.save({"knowledge": {"formula_allowed_functions": ["SUM", "AVG"]}}, target_path=Path(tmp) / "u.yaml")
            self.assertEqual(ok.get("knowledge.formula_allowed_functions"), ["SUM", "AVG"])
            self.assertEqual(fa.resolve_allowed_functions(ok, svc), frozenset({"SUM", "AVG"}))


class TestNeutralPackFormulas(unittest.TestCase):
    """Every formula text of the neutral pack and of extra_formulas.yaml, with the expected outcome written here."""

    _EXPECTED_DEFINITIONS = {
        "SALES_TOTAL": "ok",
        "SALES_SUM": "ok",
        "RETURN_GAP": "ok",
        "NET_SALES": "ok",
        "CORE_AMOUNT_SUM": "ok",
        "SHIPPING_TOTAL": "ok",
        "LINES_TOTAL": "ok",
        "BUYER_COUNT": "ok",
        "TOTAL_BALANCE": "ok",
        "TARGET_TOTAL": "ok",
        "FULFIL_RATE/SUM_OVER_SUM": "ok",
        "FULFIL_RATE/SUM_OVER_PEAK": "ok",
        "AVG_ROW_FULFIL": "ok:row_ratio_average",
    }
    _EXPECTED_EXTRA = {
        "EX_CASE_TEXT_COMPARE": "ok",
        "EX_CASE_NUMERIC_COMPARE": "ok",
        "EX_CASE_NESTED": "ok",
        "EX_COUNT_DISTINCT": "ok",
        "EX_NULLIF_RATIO": "ok",
        "EX_NESTED_AGG": "reject:NESTED_AGGREGATE",
        "EX_RAW_SQL": "reject:RAW_SQL",
        "EX_CM01_FILTERED_SUM": "ok",
    }

    @staticmethod
    def _summary(res: fa.FormulaCheck) -> str:
        if not res.ok:
            return f"reject:{res.reason}"
        return "ok:row_ratio_average" if res.row_ratio_average else "ok"

    def test_definitions_yaml_formulas(self) -> None:
        defs = yaml.safe_load((_PACK / "definitions.yaml").read_text(encoding="utf-8"))
        measures = frozenset(defs["standard_fields"]) | {k["id"] for k in defs["kpis"]}
        got: dict[str, str] = {}
        for kpi in defs["kpis"]:
            if "formula" in kpi:
                got[kpi["id"]] = self._summary(fa.check_formula(kpi["formula"], measures=measures, dimensions=_DIMS, where=kpi.get("where")))
            for name, var in (kpi.get("formula_variants") or {}).items():
                got[f"{kpi['id']}/{name}"] = self._summary(fa.check_formula(var["formula"], measures=measures, dimensions=_DIMS))
        self.assertEqual(got, self._EXPECTED_DEFINITIONS)

    def test_extra_formulas_yaml(self) -> None:
        extra = yaml.safe_load((_PACK / "extra_formulas.yaml").read_text(encoding="utf-8"))
        defs = yaml.safe_load((_PACK / "definitions.yaml").read_text(encoding="utf-8"))
        measures = frozenset(defs["standard_fields"]) | {k["id"] for k in defs["kpis"]}
        got = {e["id"]: self._summary(fa.check_formula(e["formula"], measures=measures, dimensions=_DIMS)) for e in extra["formulas"]}
        self.assertEqual(got, self._EXPECTED_EXTRA)

    def test_dated_definitions_formulas_all_pass_except_the_hidden_references(self) -> None:
        dated = yaml.safe_load((_G3_DIR / "neutral_pack" / "dated_definitions.yaml").read_text(encoding="utf-8"))
        defs = yaml.safe_load((_PACK / "definitions.yaml").read_text(encoding="utf-8"))
        measures = frozenset(defs["standard_fields"]) | {k["id"] for k in defs["kpis"]}
        for item in dated["items"] + dated["rebuild_items"]:
            res = fa.check_formula(item["formula"], measures=measures, dimensions=_DIMS)
            if item.get("hidden_ref"):
                self.assertEqual(res.reason, fa.REASON_UNKNOWN_IDENTIFIER, item["item_id"])
            else:
                self.assertTrue(res.ok, item["item_id"])

    def test_formula_hash_feeds_a_traceable_item_provenance(self) -> None:
        res = _check("SUM(sales_amount)")
        prov = km.build_provenance({"s": 1}, [("f", b"x", None)], formula_hash=res.formula_hash, dialect=res.dialect, sqlglot_version=res.sqlglot_version)
        self.assertEqual(prov.formula_hash, res.formula_hash)


_WFM_DEFINITIONS = (
    Path(__file__).resolve().parents[2]
    / "AutoRAG_Opus_Handoff" / "auto_rag_v6_4_agent_kit" / "CX_Knowledge_Assistant_Build_Kit"
    / "domain" / "packs" / "contact_center_wfm" / "definitions.yaml"
)
_ROW_RATIO = "ok:row_ratio_average"
_PARAM = "reject:" + fa.REASON_PARAMETER_REFERENCE
_UNKNOWN = "reject:" + fa.REASON_UNKNOWN_IDENTIFIER
# Every line of the WFM definitions.yaml that is not a plain "ok"; any other formula or where line must be "ok".
_WFM_EXPECTED_NOT_PLAIN_OK = {
    989: _PARAM,
    1326: _ROW_RATIO,
    1366: _PARAM,
    1500: _PARAM,
    1769: _PARAM,
    2385: _ROW_RATIO,
    2511: _PARAM,
    2525: _PARAM,
    2805: _PARAM,
    2821: _PARAM,
    3431: _UNKNOWN,
}
_WFM_EXPLICIT = {774: "ok", 1313: "ok", 1326: _ROW_RATIO, 3431: _UNKNOWN}
_WFM_FORMULA_COUNT = 200
_WFM_WHERE_COUNT = 1


def _wfm_nodes() -> list[tuple[str, int, str]]:
    from yaml.nodes import MappingNode, ScalarNode

    text = _WFM_DEFINITIONS.read_text(encoding="utf-8")
    found: list[tuple[str, int, str]] = []

    def walk(node: object) -> None:
        if isinstance(node, MappingNode):
            for key, val in node.value:
                if isinstance(key, ScalarNode) and key.value in ("formula", "where") and isinstance(val, ScalarNode):
                    found.append((key.value, val.start_mark.line + 1, val.value))
                walk(val)
        elif hasattr(node, "value") and isinstance(node.value, list):  # type: ignore[attr-defined]
            for child in node.value:  # type: ignore[attr-defined]
                walk(child)

    walk(yaml.compose(text))
    return found


class TestWfmPackFormulas(unittest.TestCase):
    """The installed WFM pack: expected outcome per formula line, written here, not derived from the checker."""

    def test_every_wfm_formula_and_where_has_the_expected_outcome(self) -> None:
        doc = yaml.safe_load(_WFM_DEFINITIONS.read_text(encoding="utf-8"))
        measures = frozenset(doc["standard_fields"]) | {k["id"] for k in doc["kpis"]}
        params = frozenset((doc.get("parameters") or {}).keys())
        nodes = _wfm_nodes()
        self.assertEqual(sum(1 for n in nodes if n[0] == "formula"), _WFM_FORMULA_COUNT)
        self.assertEqual(sum(1 for n in nodes if n[0] == "where"), _WFM_WHERE_COUNT)
        got: dict[int, str] = {}
        for kind, line, text in nodes:
            if kind == "formula":
                res = fa.check_formula(text, measures=measures, dimensions=frozenset(), parameters=params)
            else:
                res = fa.check_formula("offered", measures=measures, dimensions=frozenset(), parameters=params, where=text)
            if not res.ok:
                got[line] = "reject:" + str(res.reason)
            else:
                got[line] = _ROW_RATIO if res.row_ratio_average else "ok"
        self.assertEqual({k: v for k, v in got.items() if v != "ok"}, _WFM_EXPECTED_NOT_PLAIN_OK)
        for line, expected in _WFM_EXPLICIT.items():
            self.assertEqual(got[line], expected, line)
        self.assertEqual(sum(1 for v in got.values() if v.startswith("ok")), _WFM_FORMULA_COUNT + _WFM_WHERE_COUNT - 9)
        self.assertEqual(sum(1 for v in got.values() if v == _PARAM), 8)
        self.assertEqual(sum(1 for v in got.values() if v == _UNKNOWN), 1)

    def test_wfm_where_comparison_passes(self) -> None:
        res = fa.check_formula(
            "offered", measures=frozenset({"offered"}), dimensions=frozenset(), where="offered > 0"
        )
        self.assertTrue(res.ok)


class TestFormulaLabelFromStrings(unittest.TestCase):
    """S4 carried item: the label put in front of a refusal comes from strings.en.yaml, not from code."""

    def test_the_label_is_a_strings_key_and_no_english_label_is_in_the_module(self) -> None:
        label = get_message("MSG-KNW-FORMULA-LABEL")
        self.assertEqual(label, "The formula")
        self.assertNotIn(label, Path(fa.__file__).read_text(encoding="utf-8"))

    def test_a_refused_formula_message_is_built_with_that_label(self) -> None:
        res = fa.check_formula("SUM(AVG(a))", measures=frozenset({"a"}), dimensions=frozenset())
        self.assertFalse(res.ok)
        self.assertEqual(res.message, fa.refusal_message(get_message("MSG-KNW-FORMULA-LABEL"), res))


class TestDisplayKeepsDistinctAndCastTarget(unittest.TestCase):
    """Round 4e (OWN-21): the owner-visible formula text keeps DISTINCT and the CAST target; the hash is untouched by display."""

    def _shown(self, text: str) -> tuple[str, fa.FormulaCheck]:
        res = _check(text)
        self.assertTrue(res.ok, res.message)
        return fa.normalized_formula_text(res.ast), res

    def test_count_distinct_and_count_display_differently(self) -> None:
        plain, plain_res = self._shown("COUNT(sales_amount)")
        distinct, distinct_res = self._shown("COUNT(DISTINCT sales_amount)")
        self.assertNotEqual(plain, distinct)
        self.assertIn("DISTINCT", distinct)
        self.assertNotIn("DISTINCT", plain)
        self.assertNotEqual(plain_res.formula_hash, distinct_res.formula_hash)

    def test_cast_targets_display_differently_and_name_the_type(self) -> None:
        as_int, _ = self._shown("CAST(sales_amount AS INT)")
        as_float, _ = self._shown("CAST(sales_amount AS FLOAT)")
        as_dec, _ = self._shown("CAST(sales_amount AS DECIMAL(10, 2))")
        self.assertEqual(len({as_int, as_float, as_dec}), 3)
        self.assertIn("INT", as_int)
        self.assertIn("FLOAT", as_float)
        self.assertIn("DECIMAL(10, 2)", as_dec)
        self.assertIn(" AS ", as_int)

    def test_display_is_read_only_and_the_hash_does_not_change(self) -> None:
        for text in ("COUNT(DISTINCT sales_amount)", "CAST(sales_amount AS INT)", "SUM(sales_amount) / COUNT(DISTINCT buyers)"):
            res = _check(text)
            before = json.dumps(res.ast, sort_keys=True)
            first = fa.normalized_formula_text(res.ast)
            self.assertEqual(first, fa.normalized_formula_text(res.ast))
            self.assertEqual(before, json.dumps(res.ast, sort_keys=True))
            self.assertEqual(res.formula_hash, _check(text).formula_hash)

    def test_the_shown_text_checks_again_to_the_same_hash(self) -> None:
        for text in ("COUNT(DISTINCT sales_amount)", "CAST(sales_amount AS INT)", "CAST(sales_amount AS DECIMAL(10, 2))"):
            shown, res = self._shown(text)
            again = _check(shown)
            self.assertTrue(again.ok, again.message)
            self.assertEqual(again.formula_hash, res.formula_hash, shown)


if __name__ == "__main__":
    unittest.main()
