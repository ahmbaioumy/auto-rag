"""One practice database as the app has it after "use the recommended choices": real Build, no pack, no started app."""
from __future__ import annotations

import dataclasses
import sys
import tempfile
from pathlib import Path

import common

sys.path.insert(0, str(common.ROOT))
from autorag.engine import generated_measures as gm  # noqa: E402
from autorag.engine import knowledge_store as ks  # noqa: E402
from autorag.engine import answer_factory as af  # noqa: E402
from autorag.engine.audit import AuditStore  # noqa: E402
from autorag.tests import test_app3_rights as tr  # noqa: E402  (users and rights, as the engine tests make them)
from autorag.tests import test_run_measures as trm  # noqa: E402  (real Build and engine without a pack)

USER = "ann"


class _Cleanups(list):
    def addCleanup(self, function, *args, **kwargs):  # noqa: N802 - the one method of TestCase the helpers use
        self.append((function, args, kwargs))


class World(trm._World):  # noqa: SLF001
    def __init__(self, db: Path) -> None:  # pylint: disable=super-init-not-called
        self.case = _Cleanups()
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.case.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = db
        self.svc = trm._service(db)  # noqa: SLF001
        self.cfg = self.svc.load()
        settings = dataclasses.replace(ks.StoreSettings.from_config(self.svc), store_folder=str(self.root / "store"))
        self.store = ks.KnowledgeStore(settings)
        self.audit = AuditStore(self.root / "audit.sqlite")
        self.source = trm.kb.KnowledgeSource(trm.SRC, self.connect)
        self.hidden: tuple[str, ...] = ()

    def close(self) -> None:
        for function, args, kwargs in reversed(self.case):
            function(*args, **kwargs)


def ready(name: str) -> tuple[World, object, object, int]:
    """(world, engine, catalogue, confirmed): Build, then the recommended choices, then the engine of the published data."""
    world = World(common.database(name))
    auth = tr._auth(world.case)  # noqa: SLF001
    auth.grant_resource("analyst", [trm.SRC])
    world.build()
    confirmed = gm.confirm_all_clear(world.store, world.model(), by="admin", audit=world.audit, config_service=world.svc)
    engine = world.engine(auth)
    catalogue = engine._catalogue_for(world.store.active_generation())  # noqa: SLF001
    return world, engine, catalogue, len(confirmed)


def lists(catalogue) -> dict:
    """Permitted figures, groups and periods with a readable name, the table and one line of meaning. No personal columns:
    the Build leaves them out of the measures and groups."""
    model = catalogue.model
    measures = {m.id: m for m in model.measures}
    tables = {t.name: t for t in model.tables}
    figures = []
    for spec in catalogue.metrics:
        inner = spec.formula[spec.formula.index("(") + 1:spec.formula.rindex(")")].split()[-1]
        measure = measures[inner]
        figures.append({"id": spec.metric_id, "name": spec.name, "table": measure.table, "meaning": spec.definition,
                        "date": tables[measure.table].time_column or ""})
    groups = [{"id": d.id, "name": " ".join(gm.words_of(d.column)), "table": d.table, "column": d.column,
               "meaning": f"{' '.join(gm.words_of(d.column))} of the {' '.join(gm.words_of(d.table.split('.')[-1]))}"}
              for d in model.dimensions]
    links = [f"{l.child_table}.{l.child_column} -> {l.parent_table}" for l in model.links if l.accepted]
    periods = [{"id": "year", "meaning": "calendar year of the figure's date"},
               {"id": "month", "meaning": "calendar month of the figure's date"}]
    return {"figures": figures, "groups": groups, "periods": periods, "links": links}
