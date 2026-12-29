"""Deterministic non-call topic generators used by live SQL parity tests."""
from __future__ import annotations

import random
from typing import Any


def generate_topic(topic: str, seed: int, rows: int) -> tuple[str, list[dict[str, Any]], dict[str, str]]:
    rng = random.Random(seed)
    if topic == "shipments":
        table = "shipment data"
        columns = {"identity": "shipment ref", "amount": "select", "dimension": "destination", "date": "shipped on"}
        values = [
            {columns["identity"]: f"S{index}", columns["amount"]: rng.randrange(1, 500),
             columns["dimension"]: rng.choice(("North", "South", "East", "West")),
             columns["date"]: f"2026-{rng.randrange(1, 13):02d}-{rng.randrange(1, 28):02d}"}
            for index in range(rows)
        ]
    elif topic == "warehouse_stock":
        table = "مخزون اليومي"
        columns = {"identity": "معرف الصنف", "amount": "رصيد الكمية", "dimension": "المستودع", "date": "تاريخ الرصد"}
        values = [
            {columns["identity"]: f"SKU{index}", columns["amount"]: rng.randrange(0, 10000),
             columns["dimension"]: rng.choice(("دبي", "العين", "الشارقة")),
             columns["date"]: f"2026-{rng.randrange(1, 13):02d}-{rng.randrange(1, 28):02d}"}
            for index in range(rows)
        ]
    else:
        raise ValueError("unknown_generated_topic")
    if values:
        values[0][columns["dimension"]] = "'; DROP TABLE x;--"
    return table, values, columns

