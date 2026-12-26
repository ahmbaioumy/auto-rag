"""One practice database as the app has it: real Build, no pack, no started app; rights of one test user."""
from __future__ import annotations

import dataclasses
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from autorag.engine import answer_factory as af  # noqa: E402
from autorag.engine import answer_model as am  # noqa: E402
from autorag.engine import knowledge_build as kb  # noqa: E402
from autorag.engine import generated_measures as gm  # noqa: E402
from autorag.engine import knowledge_store as ks  # noqa: E402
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


def start(db: Path) -> tuple[World, object]:
    world = World(db)
    auth = tr._auth(world.case)  # noqa: SLF001
    auth.grant_resource("analyst", [trm.SRC])
    world.build()
    return world, auth


def say_yes_to_name_cards(world: World) -> None:
    """The admin's one Yes per card "show these names in answers?"."""
    for card in [p for p in gm.list_proposals(world.model()) if p.kind == gm.P_NAMES and not p.decision]:
        gm.confirm_one(world.store, world.model(), card.subject, gm.USE, by="admin")


def confirm(world: World, *, everything: bool) -> None:
    """"Use the recommended choices"; `everything`: the admin then confirms each other column that is not personal for what it
    may be used for (amount: total, price or score: average, a product: total), one by one as on the page."""
    gm.confirm_all_clear(world.store, world.model(), by="admin")
    am.accept_recommended(world.store, world.model, by="admin")
    if not everything:
        return
    links = [am.Confirmation("link", s.subject, "accept", by="admin") for s in world.model().link_states
             if s.clear or s.state == am.L_UNCONFIRMED]
    if links:
        kb.save_confirmations(world.store, links)
    build = world.model()
    roles = {e.id: e.role for e in build.entries}
    records = []
    for p in gm.list_proposals(build):
        if p.decision or p.kind in (gm.P_PERSONAL, gm.P_NAMES) or not p.allowed:
            continue
        choice = next((c for c in (gm.SUM, gm.AVG, gm.LAST, gm.USE) if c in p.allowed), "")
        if roles.get(p.subject) in (gm.R_ID, gm.R_PERSONAL) or not choice:
            continue
        records.append(gm.decision(p.subject, choice, by="admin", table=p.table, column=p.column,
                                   column_type=gm._column_type(build, p)))  # noqa: SLF001
    if records:
        gm._save(world.store, records, None, world.svc, "confirm_one", "admin")  # noqa: SLF001
