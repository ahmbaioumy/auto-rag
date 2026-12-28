"""temporary diagnosis, only in the ci snapshot"""
from unittest import mock

from autorag import app_main
from autorag.engine import generated_measures as gm
from autorag.engine import loose_values, read_words
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_detail31 as d
from autorag.tests import test_run_measures as trm
from autorag.tests import test_run_speed as sp
from autorag.ui import understood_pages as up

setUpModule = tr.setUpModule
tearDownModule = tr.tearDownModule


def show(tag, out):
    print(tag, out.message_id, repr(out.message[:200]), repr((out.text or "")[:200]), [c.label for c in out.choices or ()])


class Dbg(d.unittest.TestCase):
    def test_alpha(self):
        spec, seed = d._WORLDS["cafe"], 2
        with mock.patch.object(trm, "_db", lambda path: d._make(path, spec, seed)):
            world = trm._World(self)
        world.hidden = ()
        auth = tr._auth(self)
        auth.grant_resource("analyst", [trm.SRC])
        world.build()
        admin = app_main.AdminKnowledge(world.store, trm.SRC, world.svc)
        gm.confirm_all_clear(world.store, world.model(), by="admin")
        for p in gm.list_proposals(world.model()):
            wanted = "avg" if p.column in ("unit_price", "units_in_stock") else p.proposal
            if wanted not in ("", gm.HIDDEN):
                gm.confirm_one(world.store, world.model(), p.subject, wanted, by="admin")
        for table in (spec[2], spec[3]):
            up.open_names(admin, "admin", f"{table}.*names")
        engine = world.engine(auth)
        cat = engine.catalogue_now()
        print("DIMS", [f"{x.table}.{x.column}" for x in cat.model.dimensions])
        print("ENTRIES", [x["id"] for x in engine._plan_way._listing(cat, "ann")] if hasattr(engine, "_plan_way") else "")
        print("MENUS", [(x.table, x.column, getattr(x, "kind", ""), getattr(x, "column_type", "")) for x in cat.entries if "menu" in x.table])
        print("PROPS", [(p.subject, p.kind, p.proposal, bool(p.decision)) for p in gm.list_proposals(world.model()) if "menu" in p.subject or "name" in p.subject])
        with mock.patch.object(trm, "_db", lambda path: d._make(path, spec, seed)):
            pass
        real, unk = loose_values.find, read_words.unknown

        def find(question, unknown, values, *a):
            out = real(question, unknown, values, *a)
            print("FIND", repr(question), unknown, [v for v in values if v.lower().startswith(("alp", "beta"))][:6], len(values), out)
            return out

        with mock.patch.object(loose_values, "find", find):
            show("ALPHA", engine.answer("What is the average unit price of our Alpha?", "ann"))

    def test_orphan(self):
        world = trm._World(self)
        with d.sqlite3.connect(world.db) as conn:
            conn.executescript("ALTER TABLE orders RENAME TO declared; CREATE TABLE orders AS SELECT * FROM declared; "
                               "DROP TABLE declared; CREATE UNIQUE INDEX orders_key ON orders (id);"
                               "UPDATE orders SET customer_id = 999 WHERE id = 1;")
        auth = tr._auth(self)
        auth.grant_resource("analyst", [trm.SRC])
        world.build()
        gm.confirm_one(world.store, world.model(), "orders.amount", gm.SUM, by="admin")
        for q in ("What is the total amount in orders per region?", "What is the total amount in orders by customer region?"):
            show("ORPHAN " + q, world.engine(auth).answer(q, "ann"))

    def test_names(self):
        world, auth = sp.TheLastUpdateIsNamed._world(self)
        for name in (sp._INVENTED, "Wesst", "Sacramento"):
            show(name, world.engine(auth).answer(f"What is the total amount in orders for {name}?", "ann"))
