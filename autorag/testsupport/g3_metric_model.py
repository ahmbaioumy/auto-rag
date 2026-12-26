"""WO-G3-KNOW S5b test support: the metric-guard model of the neutral G3 fixture and its imported knowledge items.

Built only from the fixture files (field_map.yaml, definitions.yaml, dated_definitions.yaml) plus the table grains and links that
the fixture spec states; shared by the tests and the proof so both use one description of the fixture. Never shipped.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from autorag.engine import knowledge_import as ki
from autorag.engine import metric_guards as mg
from autorag.engine.config import ConfigService
from autorag.testsupport import g3_fixture

G3_DIR = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "g3"
PACK = G3_DIR / "neutral_pack"
DATED = PACK / "dated_definitions.yaml"
TIME_UNITS = ("day", "month")


def build_model() -> mg.Model:
    fm = yaml.safe_load((G3_DIR / "field_map.yaml").read_text(encoding="utf-8"))
    defs = yaml.safe_load((PACK / "definitions.yaml").read_text(encoding="utf-8"))
    measures = tuple(
        mg.Measure(
            id=name, table=meta["table"], column=meta["column"], additivity=defs["standard_fields"][name]["additivity"],
            aggregate=meta.get("aggregate"),
        )
        for name, meta in fm["fields"].items()
    )
    dimensions = tuple(mg.Dimension(id=name, table=meta["table"], column=meta["column"]) for name, meta in fm["dimensions"].items())
    dimensions += (
        mg.Dimension(id="line_product", table="order_lines", column="product_id"),
        mg.Dimension(id="fulfil_store", table="daily_fulfilment", column="store_id"),
        mg.Dimension(id="fulfil_id", table="daily_fulfilment", column="fulfil_id"),
    )
    tables = (
        mg.Table("stores", ("store_id",), label="store"),
        mg.Table("products", ("product_id",), label="product"),
        mg.Table("orders", ("order_id",), time_column="placed_at", time_unit="day", label="order"),
        mg.Table("order_lines", ("line_id",), label="order line"),
        mg.Table("accounts", ("account_id",), label="account"),
        mg.Table("account_balances", ("account_id", "snapshot_date"), time_column="snapshot_date", time_unit="day",
                 label="account and day", entity_columns=("account_id",)),
        mg.Table("store_month_targets", ("store_id", "month_key"), time_column="month_key", time_unit="month", label="store and month"),
        mg.Table("daily_sales", ("store_id", "sale_date"), time_column="sale_date", time_unit="day", label="store and day"),
        mg.Table("daily_fulfilment", ("fulfil_id",), time_column="fulfil_date", time_unit="day", label="fulfilment row"),
        mg.Table("core_metric_sales", ("core_id",), label="generated row"),
    )
    links = (
        mg.Link("orders", "store_id", "stores", "store_id", accepted=True),
        mg.Link("order_lines", "order_id", "orders", "order_id", accepted=True),
        mg.Link("order_lines", "product_id", "products", "product_id", accepted=True),
        mg.Link("accounts", "store_id", "stores", "store_id", accepted=True),
        mg.Link("account_balances", "account_id", "accounts", "account_id", accepted=True),
        mg.Link("store_month_targets", "store_id", "stores", "store_id", accepted=True),
        mg.Link("daily_sales", "store_id", "stores", "store_id", accepted=True),
        mg.Link("daily_fulfilment", "store_id", "stores", "store_id", accepted=True),
    )
    return mg.Model(tables=tables, measures=measures, dimensions=dimensions, links=links, time_units=TIME_UNITS)


def load_items() -> list[Any]:
    """The pack KPIs and the dated fixture items, imported the way the product imports them (no snapshot needed)."""
    svc = ConfigService()
    fm = yaml.safe_load((G3_DIR / "field_map.yaml").read_text(encoding="utf-8"))
    res = ki.import_knowledge(
        config=g3_fixture.g3_scan_config(svc), config_service=svc, pack_dirs=[PACK], item_files=[DATED],
        dimensions=frozenset(fm["dimensions"]),
    )
    return list(res.items)


def kpi_formula(items: list[Any], kpi_id: str) -> str:
    """The stored (normalised) formula text of a pack KPI, exactly what the registry holds."""
    return str(next(i for i in items if i.item_id == f"neutral_g3:{kpi_id}").content["formula_text"])
